// The RPG (docs/plans/SCIFI_RPG_PLAN.md, wave R3; binding mocks docs/mocks/rpg/c-director.html
// for play and hub-d-campaign.html for everything around it). Home leads with what waits on
// the owner, then the games, the campaigns and the characters. Every list wears the swipe
// rail (owner, 2026-12-08) with the actions that fit it: a game pauses or goes; a campaign is
// renamed, archived or deleted; a character is edited or deleted. Deletes arm, then confirm.
// Only Traveller shows (owner, 2026-12-12): the box still keeps any dice-pool campaign,
// character or game, but the hub neither lists nor makes them.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  type RpgCampaign,
  type RpgCampaignRow,
  type RpgCharacter,
  type RpgGame,
  type RpgPlot,
  type RpgSetting,
  api,
} from "../api/client";
import { Sheet } from "../components/Sheet";
import { type RailAction, SwipeRow } from "../components/SwipeRow";
import { useArm } from "../components/growbotArm";
import {
  ArchiveIcon,
  PauseIcon,
  PencilIcon,
  PlayIcon,
  SpeakerIcon,
  TrashIcon,
  UndoIcon,
} from "../components/icons";
import { CampaignView } from "../rpg/CampaignView";
import { ImportCharacter } from "../rpg/CharacterExport";
import { Portrait } from "../rpg/CharacterView";
import { GameView } from "../rpg/GameView";
import { SeatSetup } from "../rpg/SeatSetup";
import { VoicesSheet } from "../rpg/VoicesSheet";
import { errorText } from "../rpg/bits";
import { gameBadge, ownerPending, ownerSeat, seatName, title } from "../rpg/game";
import { TravellerShop } from "../rpg/traveller/Gear";
import { TravellerCreate } from "../rpg/traveller/TravellerCreate";
import { isTraveller } from "../rpg/traveller/TravellerPlay";
import { TravellerSheet } from "../rpg/traveller/TravellerSheet";
import "./rpg.css";
import { useLastValue } from "../lastValue";

type View =
  | { at: "home" }
  | { at: "game"; id: number }
  | { at: "campaign"; id: number }
  | { at: "traveller-new" }
  | { at: "traveller"; id: number }
  | { at: "traveller-sheet"; id: number }
  | { at: "traveller-shop"; id: number }
  | { at: "setup"; campaign: RpgCampaign; plot: RpgPlot | null };

export function RpgScreen() {
  // A stack, so Back from a game opened out of a campaign lands on the campaign.
  const [stack, setStack] = useState<View[]>([{ at: "home" }]);
  const view = stack[stack.length - 1] as View;
  const push = useCallback((v: View) => setStack((s) => [...s, v]), []);
  const pop = useCallback(() => setStack((s) => (s.length > 1 ? s.slice(0, -1) : s)), []);
  // Only while `from` is still on top: a save that lands after Back must not replace the
  // screen the owner went back to.
  const replace = useCallback(
    (from: View, v: View) =>
      setStack((s) => (s[s.length - 1] === from ? [...s.slice(0, -1), v] : s)),
    [],
  );

  switch (view.at) {
    case "game":
      return <GameView key={view.id} id={view.id} onClose={pop} />;
    case "campaign":
      return (
        <CampaignView
          key={view.id}
          id={view.id}
          onOpenCharacter={(id) => push({ at: "traveller-sheet", id })}
          onSetTable={(campaign, plot) => push({ at: "setup", campaign, plot })}
          onClose={pop}
        />
      );
    case "traveller-new":
      return (
        <TravellerCreate
          id={null}
          onStarted={(id) => replace(view, { at: "traveller", id })}
          onClose={pop}
        />
      );
    case "traveller":
      return <TravellerCreate id={view.id} onStarted={() => {}} onClose={pop} />;
    case "traveller-sheet":
      return (
        <TravellerSheet
          id={view.id}
          onLifepath={() => push({ at: "traveller", id: view.id })}
          onShop={() => push({ at: "traveller-shop", id: view.id })}
          onClose={pop}
        />
      );
    case "traveller-shop":
      return <TravellerShop key={view.id} id={view.id} onClose={pop} />;
    case "setup":
      return (
        <SeatSetup
          campaign={view.campaign}
          plot={view.plot}
          onStarted={(id) => replace(view, { at: "game", id })}
          onClose={pop}
        />
      );
    default:
      return <Home onOpen={push} />;
  }
}

const TRAVELLER = "traveller";

const characterView = (ch: RpgCharacter): View => ({ at: "traveller-sheet", id: ch.id });

/** The home screen's three lists, kept together as one copy. */
interface RpgHomeLists {
  games: RpgGame[];
  campaigns: RpgCampaignRow[];
  characters: RpgCharacter[];
}

const NONE_CAMPAIGNS: RpgCampaignRow[] = [];
const NONE_CHARACTERS: RpgCharacter[] = [];

function Home({ onOpen }: { onOpen: (v: View) => void }) {
  // Opens on the lists the last visit read, so the shelf is full at once.
  const [home, setHome] = useLastValue<RpgHomeLists>("rpg.home");
  const games = home?.games ?? null;
  const campaigns = home?.campaigns ?? NONE_CAMPAIGNS;
  const characters = home?.characters ?? NONE_CHARACTERS;
  // Every read takes a number and only the newest lands: an action reloads while the opening
  // read may still be out, and that older answer must not put back what the action changed.
  const reads = useRef(0);
  const [settings, setSettings] = useState<RpgSetting[]>([]);
  const [error, setError] = useState("");
  const [rail, setRail] = useState<string | null>(null);
  const [railSeq, setRailSeq] = useState(0);
  const [showArchived, setShowArchived] = useState(false);
  const [shopping, setShopping] = useState(false);
  const [voicing, setVoicing] = useState(false);
  const [creating, setCreatingState] = useState(false);
  // Which opening of the new-campaign sheet is up (0 for none), so a save that lands after
  // the sheet was dismissed, or dismissed and opened again, doesn't jump into its campaign.
  const sheetSeq = useRef(0);
  const sheetUp = useRef(0);
  const setCreating = (on: boolean) => {
    sheetUp.current = on ? ++sheetSeq.current : 0;
    setCreatingState(on);
  };
  const [settingsError, setSettingsError] = useState("");
  const [renaming, setRenaming] = useState<RpgCampaignRow | null>(null);
  const { isArmed, arm } = useArm();

  const load = useCallback(async () => {
    const n = ++reads.current;
    // Each list loads on its own: a box without one of the RPG's routes still shows the rest.
    const [g, c, ch] = await Promise.allSettled([
      api.rpgGames(),
      api.rpgCampaigns(),
      api.rpgCharacters(),
    ]);
    if (n !== reads.current) return;
    // A list that failed keeps what is shown (the last visit's copy, or nothing).
    setHome((prev) => ({
      games: g.status === "fulfilled" ? g.value.filter(isTraveller) : (prev?.games ?? []),
      campaigns:
        c.status === "fulfilled"
          ? c.value.filter((x) => x.ruleset === TRAVELLER)
          : (prev?.campaigns ?? []),
      characters:
        ch.status === "fulfilled"
          ? ch.value.filter((x) => x.ruleset === TRAVELLER)
          : (prev?.characters ?? []),
    }));
    const failed = [g, c, ch].find((r) => r.status === "rejected");
    setError(failed && failed.status === "rejected" ? errorText(failed.reason) : "");
  }, [setHome]);

  useEffect(() => {
    void load();
    api
      .rpgSettings()
      .then((all) => setSettings(all.filter((x) => x.ruleset === TRAVELLER)))
      .catch((e: unknown) => setSettingsError(errorText(e)));
  }, [load]);

  async function act(fn: () => Promise<unknown>) {
    setRail(null);
    try {
      await fn();
    } catch (e) {
      setError(errorText(e));
      return;
    }
    await load();
  }

  function railOpen(key: string) {
    return {
      open: rail === key,
      onOpenChange: (o: boolean) => {
        if (o) setRailSeq((n) => n + 1);
        setRail(o ? key : null);
      },
    };
  }

  // The second tap of an armed delete does it; the first only arms.
  function del(key: string, fn: () => Promise<unknown>): RailAction {
    const armKey = `${key}:${railSeq}`;
    return {
      key: "delete",
      label: "delete",
      tone: "delete",
      icon: <TrashIcon size={18} />,
      armed: isArmed(armKey),
      armedLabel: "sure?",
      onClick: () => {
        if (arm(armKey)) void act(fn);
      },
    };
  }

  const waiting = (games ?? []).filter((g) => g.status !== "done" && ownerPending(g));
  const shown = campaigns.filter((c) => !!c.archived === showArchived);
  const archivedCount = campaigns.filter((c) => c.archived).length;
  const settingName = (id: string) => settings.find((s) => s.id === id)?.name ?? id;

  // Finished, living Travellers: who the outfitting shop can serve.
  const shoppers = characters.filter((ch) => {
    const path = (ch.sheet as unknown as { lifepath?: { step?: string } }).lifepath;
    return (
      ch.ruleset === "traveller" && path?.step === "done" && !(ch.sheet as { dead?: boolean }).dead
    );
  });

  return (
    <main className="screen-body rpg-screen">
      {error && <p className="rpg-msg bad">{error}</p>}
      {waiting.map((g) => (
        <button
          key={g.id}
          type="button"
          className="rpg-waiting"
          onClick={() => onOpen({ at: "game", id: g.id })}
        >
          <span className="rpg-yours-t">Your move</span>
          <span className="rpg-t">
            {g.title} · {seatName(ownerSeat(g), [])}
          </span>
          <span className="rpg-f">
            Scene {g.state.scene.number}: {g.state.scene.title}
          </span>
        </button>
      ))}

      <span className="rpg-label">Games</span>
      <section className="rpg-card rpg-swipe-list" aria-label="Games">
        {games === null && <p className="rpg-empty">Loading…</p>}
        {games?.length === 0 && (
          <p className="rpg-empty">No games yet. Start one from a campaign.</p>
        )}
        {(games ?? []).map((g) => {
          const badge = gameBadge(g, []);
          const actions: RailAction[] = [];
          if (g.status === "playing" || g.status === "waiting") {
            actions.push({
              key: "pause",
              label: "pause",
              tone: "archive",
              icon: <PauseIcon size={18} />,
              onClick: () => void act(() => api.rpgLifecycle(g.id, "pause")),
            });
          } else if (g.status === "paused" || g.status === "setup") {
            const go = g.status === "setup" ? "start" : "resume";
            actions.push({
              key: go,
              label: go,
              tone: "archive",
              icon: <PlayIcon size={18} />,
              onClick: () => void act(() => api.rpgLifecycle(g.id, go)),
            });
          }
          actions.push(del(`g:${g.id}`, () => api.rpgDeleteGame(g.id)));
          return (
            <SwipeRow
              key={g.id}
              className="rpg-swipe"
              label={`Open ${g.title}`}
              more={`Actions for ${g.title}`}
              {...railOpen(`g:${g.id}`)}
              onTap={() => onOpen({ at: "game", id: g.id })}
              actions={actions}
            >
              <span className="rpg-grow">
                <span className="rpg-t">{g.title}</span>
                <span className="rpg-f">
                  Scene {g.state.scene.number}: {g.state.scene.title}
                </span>
              </span>
              <span className={`rpg-badge ${badge.tone}`}>
                {badge.tone === "steel" ? "Your seat" : badge.text}
              </span>
            </SwipeRow>
          );
        })}
      </section>
      <button type="button" className="rpg-btn rpg-voices-btn" onClick={() => setVoicing(true)}>
        <SpeakerIcon size={16} />
        Voices: Vesper and NPCs
      </button>

      <div className="rpg-label-row">
        <span className="rpg-label">{showArchived ? "Archived campaigns" : "Campaigns"}</span>
        {(archivedCount > 0 || showArchived) && (
          <button type="button" className="rpg-link" onClick={() => setShowArchived(!showArchived)}>
            {showArchived ? "Active" : `Archived · ${archivedCount}`}
          </button>
        )}
      </div>
      <section className="rpg-card rpg-swipe-list" aria-label="Campaigns">
        {shown.length === 0 && (
          <p className="rpg-empty">{showArchived ? "Nothing archived." : "No campaigns yet."}</p>
        )}
        {shown.map((c) => (
          <SwipeRow
            key={c.id}
            className="rpg-swipe"
            label={`Open ${c.title}`}
            more={`Actions for ${c.title}`}
            {...railOpen(`c:${c.id}`)}
            onTap={() => onOpen({ at: "campaign", id: c.id })}
            actions={[
              {
                key: "edit",
                label: "rename",
                tone: "edit",
                icon: <PencilIcon size={18} />,
                onClick: () => {
                  setRail(null);
                  setRenaming(c);
                },
              },
              c.archived
                ? {
                    key: "unarchive",
                    label: "unarchive",
                    tone: "archive",
                    icon: <UndoIcon size={18} />,
                    onClick: () => void act(() => api.rpgUpdateCampaign(c.id, { archived: false })),
                  }
                : {
                    key: "archive",
                    label: "archive",
                    tone: "archive",
                    icon: <ArchiveIcon size={18} />,
                    onClick: () => void act(() => api.rpgUpdateCampaign(c.id, { archived: true })),
                  },
              del(`c:${c.id}`, () => api.rpgDeleteCampaign(c.id)),
            ]}
          >
            <span className="rpg-grow">
              <span className="rpg-t">{c.title}</span>
              <span className="rpg-f">
                {settingName(c.setting)} · {title(c.stage)} stage · {c.characters}{" "}
                {c.characters === 1 ? "character" : "characters"}
              </span>
            </span>
          </SwipeRow>
        ))}
      </section>
      {!showArchived && (
        <button type="button" className="rpg-btn" onClick={() => setCreating(true)}>
          New campaign
        </button>
      )}

      <span className="rpg-label">Characters</span>
      <section className="rpg-card rpg-swipe-list" aria-label="Characters">
        {characters.length === 0 && <p className="rpg-empty">No characters yet.</p>}
        {characters.map((ch) => (
          <SwipeRow
            key={ch.id}
            className="rpg-swipe"
            label={`Open ${ch.name}`}
            more={`Actions for ${ch.name}`}
            {...railOpen(`ch:${ch.id}`)}
            onTap={() => onOpen(characterView(ch))}
            actions={[
              {
                key: "edit",
                label: "edit",
                tone: "edit",
                icon: <PencilIcon size={18} />,
                onClick: () => {
                  setRail(null);
                  onOpen(characterView(ch));
                },
              },
              del(`ch:${ch.id}`, () => api.rpgDeleteCharacter(ch.id)),
            ]}
          >
            <Portrait c={ch} size="sm" />
            <span className="rpg-grow">
              <span className="rpg-t">{ch.name}</span>
              <span className="rpg-f">
                {ch.story.drive || ch.story.look || settingName(ch.setting ?? "")}
              </span>
            </span>
          </SwipeRow>
        ))}
      </section>
      <button type="button" className="rpg-btn pri" onClick={() => onOpen({ at: "traveller-new" })}>
        New Traveller
      </button>
      {shoppers.length > 0 && (
        <button type="button" className="rpg-btn" onClick={() => setShopping(true)}>
          Outfitting shop
        </button>
      )}
      {voicing && <VoicesSheet onClose={() => setVoicing(false)} />}
      {shopping && (
        <Sheet title="Who goes shopping?" onClose={() => setShopping(false)}>
          <div className="rpg-form">
            {shoppers.map((ch) => (
              <button
                key={ch.id}
                type="button"
                className="rpg-btn"
                onClick={() => {
                  setShopping(false);
                  onOpen({ at: "traveller-shop", id: ch.id });
                }}
              >
                {ch.name}
              </button>
            ))}
          </div>
        </Sheet>
      )}
      <ImportCharacter
        onImported={(ch) => {
          void load();
          onOpen(characterView(ch));
        }}
      />

      {creating && (
        <NameSheet
          heading="New campaign"
          action="Create"
          settings={settings}
          settingsError={settingsError}
          onSave={async (name, setting) => {
            const opened = sheetUp.current;
            const made = await api.rpgCreateCampaign(setting, name);
            if (sheetUp.current !== opened) return void (await load());
            setCreating(false);
            onOpen({ at: "campaign", id: made.id });
          }}
          onClose={() => setCreating(false)}
        />
      )}
      {renaming && (
        <NameSheet
          heading={`Rename ${renaming.title}`}
          action="Save"
          initial={renaming.title}
          onSave={async (name) => {
            await api.rpgUpdateCampaign(renaming.id, { title: name });
            setRenaming(null);
            await load();
          }}
          onClose={() => setRenaming(null)}
        />
      )}
    </main>
  );
}

/** A title, and for a new campaign its setting. */
function NameSheet({
  heading,
  action,
  initial = "",
  settings,
  settingsError = "",
  onSave,
  onClose,
}: {
  heading: string;
  action: string;
  initial?: string;
  settings?: RpgSetting[];
  /** Why there are no settings to pick, when reading them failed. */
  settingsError?: string;
  onSave: (name: string, setting: string) => Promise<void>;
  onClose: () => void;
}) {
  const [name, setName] = useState(initial);
  const [setting, setSetting] = useState(settings?.[0]?.id ?? "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const chosen = settings?.find((s) => s.id === setting);

  // The settings can land after the sheet opens; take the first then, or Create stays off.
  useEffect(() => {
    if (!setting && settings?.[0]) setSetting(settings[0].id);
  }, [setting, settings]);

  async function save() {
    setBusy(true);
    setError("");
    try {
      await onSave(name.trim(), setting);
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }

  return (
    <Sheet title={heading} onClose={onClose}>
      <div className="rpg-form">
        <label className="rpg-field">
          <span className="rpg-label">Title</span>
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        {settings && (
          <label className="rpg-field">
            <span className="rpg-label">Setting</span>
            <select value={setting} onChange={(e) => setSetting(e.target.value)}>
              {settings.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
        )}
        {chosen && <p className="rpg-f">{chosen.premise}</p>}
        {settings?.length === 0 && settingsError && <p className="rpg-msg bad">{settingsError}</p>}
        {error && <p className="rpg-msg bad">{error}</p>}
        <button
          type="button"
          className="rpg-btn pri"
          disabled={busy || !name.trim() || (settings !== undefined && !setting)}
          onClick={() => void save()}
        >
          {action}
        </button>
      </div>
    </Sheet>
  );
}

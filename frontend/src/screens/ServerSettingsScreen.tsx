// Server settings: what the box itself does, for every phone (DESIGN.md "Server settings and
// Device settings", binding mock docs/mocks/settings-sweep/Main.dc.html). One screen of
// categories that open in place, sorted into running the box, the assistant, and who can reach
// it. What a single phone keeps for itself is Device settings.

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { SharedPadsSheet } from "../agent/SharedPads";
import { RETENTION_DAYS, type RetentionAction } from "../agent/types";
import type {
  AppSettings,
  FeedConfig,
  GmailSettings,
  GmailTestResult,
  ImageAnalysisMode,
} from "../api/client";
import { api } from "../api/client";
import {
  JCONTROL_WARNING,
  JControlAccessLine,
  jcontrolUnasked,
  useJControlAccess,
} from "../components/JControlSettings";
import { PickOne, type PickOption } from "../components/PickOne";
import {
  SettingLine,
  SettingWarn,
  SettingsCategory,
  SettingsSection,
  SettingsSub,
  useOnClosed,
  useOpenOne,
} from "../components/SettingsList";
import { isLiveToken } from "../debugAccess";
import { publicOrigin } from "../publicOrigin";
import { DEBUG_WARNING, DebugAccessLine } from "./DebugAccessLine";
import { EngineLines, engineSummary, useEngineSettings, useEngineWord } from "./EngineSettings";
import { ExternalLlmLine } from "./ExternalLlmLine";
import { NetworkLines, networkSummary, useNetwork } from "./NetworkSettings";
import { AutoUpdateLines, autoSummary, useAutoUpdates } from "./UpdateSettings";
import { VoiceLines, WALL_WARNING, useVoiceSettings, voiceSummary } from "./VoiceSettings";
import { WebSearchLines, useWebSearch, webSummary } from "./WebSearchSettings";

export type ServerCategory =
  | "updates"
  | "engine"
  | "boxwork"
  | "voice"
  | "assistant"
  | "web"
  | "connections"
  | "network"
  | "access";

export const PLANS_WARNING = "A web page could talk it into new work with no tap from you.";
export const CALENDAR_WARNING =
  "Carries appointment titles from every area, health and finance too.";

const SAVE_FAILED = "Couldn't save that — check the connection to the box, then try again.";

type OnOff = "on" | "off";

/** A boolean setting as a two-way pick; null (not loaded yet) picks neither. */
function onOff(v: boolean | null | undefined): OnOff | null {
  return v == null ? null : v ? "on" : "off";
}

function onOffOptions(disabled = false): PickOption<OnOff>[] {
  return [
    { key: "on", label: "On", disabled },
    { key: "off", label: "Off", disabled },
  ];
}

function onOffText(v: boolean | null): string {
  return v === null ? "…" : v ? "On" : "Off";
}

function retentionKey(days: number | null): string {
  return days === null ? "forever" : String(days);
}

function retentionLabel(days: number | null): string {
  return days === null ? "Forever" : days === 365 ? "1 year" : `${days} days`;
}

/** What Gmail's Connect flow came back with (`/settings?gmail=connected|error`), if anything. */
export function gmailOutcome(search: string): string | null {
  const outcome = new URLSearchParams(search).get("gmail");
  if (!outcome) return null;
  return outcome === "connected" ? "Gmail connected." : "Couldn't connect to Gmail — try again.";
}

const IMAGE_LABEL: Record<ImageAnalysisMode, string> = {
  ocr: "Text only",
  full: "Full analysis",
};

export function ServerSettingsScreen({
  initialCategory,
}: {
  /** Open on this category, as a screen's "change it in Server settings" link does. */
  initialCategory?: ServerCategory | undefined;
}): ReactNode {
  const [open, toggle] = useOpenOne(initialCategory ?? null);

  // Server-synced: the worker and every phone read these, so they follow the account.
  const [imageMode, setImageMode] = useState<ImageAnalysisMode | null>(null);
  const [growbotPriority, setGrowbotPriority] = useState<boolean | null>(null);
  const [browseLoop, setBrowseLoop] = useState<"fast" | "b1" | null>(null);
  const [plansAutoApprove, setPlansAutoApprove] = useState<boolean | null>(null);
  // New chats' retention; undefined until loaded (null days is forever).
  const [keepNew, setKeepNew] = useState<
    { days: number | null; action: RetentionAction } | undefined
  >(undefined);
  // What Ops → Update does beyond deploying main. It lived in the box's `.env`, which the owner
  // has no terminal to reach (CLAUDE.md #10). null until the box answers.
  const [baseRefresh, setBaseRefresh] = useState<boolean | null>(null);
  const [updatesError, setUpdatesError] = useState<string | null>(null);
  const [padsOpen, setPadsOpen] = useState(false);

  const voice = useVoiceSettings();
  const web = useWebSearch();
  const jcontrol = useJControlAccess();
  const network = useNetwork();
  const autoUpdates = useAutoUpdates();
  const engine = useEngineSettings();
  const engineWord = useEngineWord();

  // Once, on open. `voice` and `engine` are new objects each render, but what they apply are
  // setters.
  // biome-ignore lint/correctness/useExhaustiveDependencies: see above.
  useEffect(() => {
    let stale = false;
    api
      .getSettings()
      .then((s: AppSettings) => {
        if (stale) return;
        setImageMode(s.image_analysis_mode);
        // The backend's defaults, so an older box that omits a field shows the truth.
        setGrowbotPriority(s.growbot_priority !== false);
        setBrowseLoop(s.browse_loop ?? "fast");
        setPlansAutoApprove(s.plans_auto_approve === true);
        setKeepNew({
          days: s.chat_retention_days ?? null,
          action: s.chat_retention_action ?? "archive",
        });
        setBaseRefresh(s.base_image_refresh !== false);
        voice.apply(s);
        engine.apply(s);
      })
      .catch(() => {
        // Unreachable box: show the defaults so the controls still work; a tap still saves.
        if (stale) return;
        setImageMode("full");
        setGrowbotPriority(true);
        setBrowseLoop("fast");
        setPlansAutoApprove(false);
        setKeepNew({ days: null, action: "archive" });
        setBaseRefresh(true);
        voice.applyDefaults();
        engine.applyDefaults();
      });
    return () => {
      stale = true;
    };
  }, []);

  // The archivist's Gmail connection. Status is booleans only (secrets never leave the box);
  // the inputs are write-only, and an empty one leaves its value unchanged.
  const [gmail, setGmail] = useState<GmailSettings | null>(null);
  // Read on the first render, so Connections can open on the Gmail line that shows it.
  const [gmailNotice] = useState(() => gmailOutcome(window.location.search));
  useEffect(() => {
    let stale = false;
    api
      .getGmailSettings()
      .then((s) => {
        if (!stale) setGmail(s);
      })
      .catch(() => {});
    // Strip the outcome off the address so a reload doesn't repeat it.
    if (gmailNotice) window.history.replaceState(null, "", window.location.pathname);
    return () => {
      stale = true;
    };
  }, [gmailNotice]);

  // The read-only appointments ICS feed: a revocable subscribe URL. Absent token = off.
  const [feed, setFeed] = useState<FeedConfig | null>(null);
  useEffect(() => {
    let stale = false;
    api
      .feedConfig()
      .then((f) => {
        if (!stale) setFeed(f);
      })
      .catch(() => {
        if (!stale) setFeed({ enabled: false, token: null });
      });
    return () => {
      stale = true;
    };
  }, []);

  // Only the count, for the closed Access row; the line reads its own list when opened, and
  // folding the category reads the count again, so a key minted or revoked inside shows.
  const [liveKeys, setLiveKeys] = useState<number | null>(null);
  const keysRead = useRef(0);
  const readLiveKeys = useCallback(() => {
    const seq = ++keysRead.current;
    api
      .debugTokens()
      .then((tokens) => {
        const now = Date.now();
        const list = Array.isArray(tokens) ? tokens : [];
        if (seq === keysRead.current)
          setLiveKeys(list.filter((t) => isLiveToken(t, now) && !t.suspended_at).length);
      })
      .catch(() => {
        if (seq === keysRead.current) setLiveKeys(0);
      });
  }, []);
  useEffect(() => {
    readLiveKeys();
    return () => {
      keysRead.current++;
    };
  }, [readLiveKeys]);
  useOnClosed(open, (id) => {
    if (id === "access") readLiveKeys();
  });

  function pickImageMode(mode: ImageAnalysisMode) {
    setImageMode(mode);
    void api.updateSettings({ image_analysis_mode: mode }).catch(() => {});
  }

  function pickBrowseLoop(loop: "fast" | "b1") {
    setBrowseLoop(loop);
    void api.updateSettings({ browse_loop: loop }).catch(() => {});
  }

  function pickKeepNew(next: { days: number | null; action: RetentionAction }) {
    const before = keepNew;
    setKeepNew(next);
    void api
      .updateSettings({ chat_retention_days: next.days, chat_retention_action: next.action })
      .catch(() => setKeepNew(before));
  }

  function pickPlansAutoApprove(on: boolean) {
    setPlansAutoApprove(on);
    void api.updateSettings({ plans_auto_approve: on }).catch(() => setPlansAutoApprove(!on));
  }

  function pickBaseRefresh(on: boolean) {
    setBaseRefresh(on);
    setUpdatesError(null);
    void api.updateSettings({ base_image_refresh: on }).catch(() => {
      setBaseRefresh(!on);
      setUpdatesError(SAVE_FAILED);
    });
  }

  function pickGrowbotPriority(on: boolean) {
    setGrowbotPriority(on);
    void api.updateSettings({ growbot_priority: on }).catch(() => setGrowbotPriority(!on));
  }

  const keepText = keepNew
    ? keepNew.days === null
      ? "Forever"
      : `${retentionLabel(keepNew.days)} · ${keepNew.action}`
    : "…";
  const connections = [
    jcontrol.access?.enabled && "JControl",
    gmail?.connected && "Gmail",
    feed?.enabled && "Calendar",
  ].filter(Boolean);

  return (
    <main className="screen-body settings sl-screen">
      <SettingsSection title="Running the box">
        <SettingsCategory
          title="Updates"
          value={[autoSummary(autoUpdates), baseRefresh === false ? "Weekly refresh off" : ""]
            .filter(Boolean)
            .join(" · ")}
          open={open === "updates"}
          onToggle={() => toggle("updates")}
        >
          <AutoUpdateLines a={autoUpdates} />
          <SettingsSub title="What an update does" sub="The next update applies a change." />
          <SettingLine
            id="refresh"
            title="Weekly security refresh"
            value={onOffText(baseRefresh)}
            changed={baseRefresh === false}
            hint="About once a week, rebuild on fresh base images so system security fixes land. That update takes longer; a failed download keeps the current images and tries again a day later."
          >
            <PickOne
              label="Weekly security refresh"
              value={onOff(baseRefresh)}
              onPick={(k) => pickBaseRefresh(k === "on")}
              options={onOffOptions(baseRefresh === null)}
            />
            {updatesError && (
              <p className="settings-meta settings-error" role="alert">
                {updatesError}
              </p>
            )}
          </SettingLine>
        </SettingsCategory>
        <SettingsCategory
          title="Engine & models"
          value={engineSummary(engine, engineWord)}
          open={open === "engine"}
          onToggle={() => toggle("engine")}
        >
          <EngineLines e={engine} engineWord={engineWord} />
        </SettingsCategory>
        <SettingsCategory
          title="Background work"
          value={
            growbotPriority === null ? "" : growbotPriority ? "GrowBot goes first" : "Always on"
          }
          open={open === "boxwork"}
          onToggle={() => toggle("boxwork")}
        >
          <SettingsSub title="While GrowBot talks" />
          <SettingLine
            id="growbot"
            title="GrowBot goes first"
            value={onOffText(growbotPriority)}
            changed={growbotPriority === false}
            hint="Pauses note analysis, ingest and scheduled jobs so a creature answers faster. At most 20 minutes, then a 10-minute catch-up."
          >
            <PickOne
              label="GrowBot priority"
              value={onOff(growbotPriority)}
              onPick={(k) => pickGrowbotPriority(k === "on")}
              options={onOffOptions(growbotPriority === null)}
            />
          </SettingLine>
        </SettingsCategory>
      </SettingsSection>

      <SettingsSection
        title="The assistant"
        sub="How jerv talks, searches and reaches your accounts. It all runs on the box."
      >
        <SettingsCategory
          title="Voice & wall display"
          value={voiceSummary(voice)}
          warnings={[voice.stream === true && WALL_WARNING]}
          open={open === "voice"}
          onToggle={() => toggle("voice")}
        >
          <VoiceLines v={voice} />
        </SettingsCategory>
        <SettingsCategory
          title="Assistant"
          value={
            keepNew === undefined || plansAutoApprove === null
              ? ""
              : `${keepNew.days === null ? "Forever" : retentionLabel(keepNew.days)} · plans ${plansAutoApprove ? "auto" : "ask"}`
          }
          warnings={[plansAutoApprove === true && PLANS_WARNING]}
          open={open === "assistant"}
          onToggle={() => toggle("assistant")}
        >
          <SettingsSub title="Chats" />
          <SettingLine
            id="keep"
            title="Keep new chats"
            value={keepText}
            hint="Counted from a chat's last message. Each chat can change its own in its Settings tab; chats you have now keep theirs."
          >
            <PickOne
              label="Keep new chats"
              value={keepNew ? retentionKey(keepNew.days) : null}
              onPick={(k) => {
                if (!keepNew) return;
                const d = RETENTION_DAYS.find((x) => retentionKey(x) === k) ?? null;
                // Forever forgets a Delete, as the server does.
                pickKeepNew({ days: d, action: d === null ? "archive" : keepNew.action });
              }}
              options={RETENTION_DAYS.map((d) => ({
                key: retentionKey(d),
                label: retentionLabel(d),
                disabled: keepNew === undefined,
              }))}
            />
            {keepNew && keepNew.days !== null && (
              <PickOne
                label="When a new chat runs out"
                value={keepNew.action}
                onPick={(a) => pickKeepNew({ ...keepNew, action: a })}
                options={[
                  { key: "archive", label: "Archive it" },
                  { key: "delete", label: "Delete it" },
                ]}
              />
            )}
          </SettingLine>
          <SettingLine
            id="pads"
            title="Shared pads"
            hint="Notes several chats share. A chat uses none until you turn them on in its Settings tab."
          >
            <button type="button" className="plan-mini" onClick={() => setPadsOpen(true)}>
              Open all pads
            </button>
            {padsOpen && <SharedPadsSheet onClose={() => setPadsOpen(false)} />}
          </SettingLine>
          <SettingsSub title="Working on its own" />
          <SettingLine
            id="plans"
            title="Auto-approve plans"
            value={onOffText(plansAutoApprove)}
            changed={plansAutoApprove === true}
            warn={plansAutoApprove === true && PLANS_WARNING}
            hint="Off: each plan waits for your Approve tap. That tap is what stops a web page from starting new work."
          >
            <PickOne
              label="Auto-approve plans"
              value={onOff(plansAutoApprove)}
              onPick={(k) => pickPlansAutoApprove(k === "on")}
              options={onOffOptions(plansAutoApprove === null)}
            />
          </SettingLine>
          <SettingLine
            id="image"
            title="Reading pictures"
            value={imageMode === null ? "…" : IMAGE_LABEL[imageMode]}
            changed={imageMode === "ocr"}
            hint="Text only copies the words in a picture. Full analysis also describes it, which facts are drawn from. Runs after sync either way."
          >
            <PickOne
              label="Reading pictures"
              value={imageMode}
              onPick={pickImageMode}
              options={(["ocr", "full"] as const).map((m) => ({ key: m, label: IMAGE_LABEL[m] }))}
            />
          </SettingLine>
          <SettingLine
            id="browse"
            title="Browser agent"
            value={browseLoop === null ? "…" : browseLoop === "fast" ? "Fast" : "Classic"}
            changed={browseLoop === "b1"}
            hint="How jerv drives a page it has to use. Classic is the older one-step loop, kept in case Fast gets a site wrong. Applies to the next browse."
          >
            <PickOne
              label="Browser agent"
              value={browseLoop}
              onPick={pickBrowseLoop}
              options={[
                { key: "fast", label: "Fast", disabled: browseLoop === null },
                { key: "b1", label: "Classic", disabled: browseLoop === null },
              ]}
            />
          </SettingLine>
        </SettingsCategory>
        <SettingsCategory
          title="Web search"
          value={webSummary(web)}
          open={open === "web"}
          onToggle={() => toggle("web")}
        >
          <WebSearchLines w={web} />
        </SettingsCategory>
        <SettingsCategory
          title="Connections"
          value={connections.length ? connections.join(" · ") : "None on"}
          warnings={[
            jcontrolUnasked(jcontrol.access) && JCONTROL_WARNING,
            feed?.enabled && CALENDAR_WARNING,
          ]}
          open={open === "connections"}
          onToggle={() => toggle("connections")}
          initialLine={gmailNotice ? "gmail" : undefined}
        >
          <SettingsSub title="Your PCs" />
          <JControlAccessLine j={jcontrol} />
          <SettingsSub title="Accounts and feeds" />
          <GmailLine gmail={gmail} setGmail={setGmail} notice={gmailNotice} />
          <CalendarFeedLine feed={feed} setFeed={setFeed} />
        </SettingsCategory>
      </SettingsSection>

      <SettingsSection title="Who can reach it">
        <SettingsCategory
          title="Network"
          value={networkSummary(network)}
          open={open === "network"}
          onToggle={() => toggle("network")}
        >
          <NetworkLines n={network} />
        </SettingsCategory>
        <SettingsCategory
          title="Access"
          value={
            liveKeys === null
              ? ""
              : liveKeys === 0
                ? "No live keys"
                : `${liveKeys} debug ${liveKeys === 1 ? "key" : "keys"} live`
          }
          warnings={[liveKeys !== null && liveKeys > 0 && DEBUG_WARNING]}
          open={open === "access"}
          onToggle={() => toggle("access")}
        >
          <SettingsSub title="Keys you have handed out" />
          <DebugAccessLine />
          <ExternalLlmLine />
        </SettingsCategory>
      </SettingsSection>
    </main>
  );
}

function GmailLine({
  gmail,
  setGmail,
  notice,
}: {
  gmail: GmailSettings | null;
  setGmail: (g: GmailSettings) => void;
  notice: string | null;
}): ReactNode {
  const [id, setId] = useState("");
  const [secret, setSecret] = useState("");
  const [token, setToken] = useState("");
  const [saving, setSaving] = useState(false);
  const [test, setTest] = useState<GmailTestResult | null>(null);

  function save() {
    const patch: { client_id?: string; client_secret?: string; refresh_token?: string } = {};
    if (id.trim()) patch.client_id = id.trim();
    if (secret.trim()) patch.client_secret = secret.trim();
    if (token.trim()) patch.refresh_token = token.trim();
    setSaving(true);
    setTest(null);
    void api
      .updateGmailSettings(patch)
      .then((s) => {
        setGmail(s);
        setId("");
        setSecret("");
        setToken("");
      })
      .finally(() => setSaving(false));
  }

  const status =
    gmail === null
      ? "…"
      : gmail.connected
        ? "Connected"
        : gmail.client_id_set || gmail.client_secret_set
          ? "Credentials saved — not connected yet"
          : "Not connected";

  return (
    <SettingLine
      id="gmail"
      title="Gmail (Archivist)"
      value={<span aria-label="Gmail connection status">{status}</span>}
      hint="Save the Client ID and secret from your Google Cloud web-application client, then Connect to approve access in Google. Secrets stay on the box."
    >
      <p className="sl-hint">Reads, labels and archives your mail. Never deletes.</p>
      <label className="settings-field">
        Client ID
        <input
          type="text"
          autoComplete="off"
          placeholder={gmail?.client_id_set ? "•••••• (saved)" : "…apps.googleusercontent.com"}
          value={id}
          onChange={(e) => setId(e.target.value)}
        />
      </label>
      <label className="settings-field">
        Client secret
        <input
          type="password"
          autoComplete="off"
          placeholder={gmail?.client_secret_set ? "•••••• (saved)" : ""}
          value={secret}
          onChange={(e) => setSecret(e.target.value)}
        />
      </label>
      <label className="settings-field">
        Refresh token
        <input
          type="password"
          autoComplete="off"
          placeholder={gmail?.refresh_token_set ? "•••••• (saved)" : ""}
          value={token}
          onChange={(e) => setToken(e.target.value)}
        />
      </label>
      <div className="settings-actions">
        <button
          type="button"
          className="seg"
          disabled={saving || (!id.trim() && !secret.trim() && !token.trim())}
          onClick={save}
        >
          {saving ? "Saving…" : "Save"}
        </button>
        <button
          type="button"
          className="seg"
          disabled={!gmail?.client_id_set || !gmail?.client_secret_set}
          // A full-page navigation, not fetch: OAuth consent needs a top-level redirect.
          onClick={() => {
            window.location.href = "/api/settings/gmail/connect";
          }}
        >
          {gmail?.connected ? "Reconnect Gmail" : "Connect Gmail"}
        </button>
        <button
          type="button"
          className="seg"
          disabled={!gmail?.connected}
          onClick={() => {
            setTest(null);
            void api.testGmailSettings().then(setTest);
          }}
        >
          Test connection
        </button>
      </div>
      {notice && <p className="settings-meta">{notice}</p>}
      {test && <p className={`settings-meta${test.ok ? "" : " settings-error"}`}>{test.detail}</p>}
    </SettingLine>
  );
}

function CalendarFeedLine({
  feed,
  setFeed,
}: {
  feed: FeedConfig | null;
  setFeed: (f: FeedConfig) => void;
}): ReactNode {
  const [copied, setCopied] = useState(false);
  const url =
    feed?.token != null ? `${publicOrigin()}/api/feed/appointments.ics?token=${feed.token}` : "";

  function generate() {
    setCopied(false);
    void api
      .rotateFeed()
      .then(setFeed)
      .catch(() => {});
  }

  function disable() {
    setCopied(false);
    void api
      .disableFeed()
      .then(() => setFeed({ enabled: false, token: null }))
      .catch(() => {});
  }

  return (
    <SettingLine
      id="calendar"
      title="Calendar feed"
      value={feed === null ? "…" : feed.enabled ? "Link on" : "Off"}
      changed={feed?.enabled === true}
      warn={feed?.enabled === true && CALENDAR_WARNING}
    >
      <PickOne
        label="Calendar feed"
        value={feed === null ? null : feed.enabled ? "on" : "off"}
        onPick={(k) => (k === "on" ? generate() : disable())}
        options={onOffOptions(feed === null)}
      />
      <SettingWarn>
        Anyone with the link sees appointment titles from every area, health and finance included.
        Keep it private; Off cuts it at once.
      </SettingWarn>
      {feed?.enabled && url && (
        <>
          <input
            className="feed-url"
            readOnly
            value={url}
            aria-label="Calendar feed URL"
            onFocus={(e) => e.currentTarget.select()}
          />
          <div className="settings-actions">
            <button
              type="button"
              className="seg"
              onClick={() => {
                void navigator.clipboard?.writeText(url);
                setCopied(true);
              }}
            >
              {copied ? "Copied" : "Copy link"}
            </button>
            <button type="button" className="seg" onClick={generate}>
              Regenerate
            </button>
          </div>
        </>
      )}
    </SettingLine>
  );
}

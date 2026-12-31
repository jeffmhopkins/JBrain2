import { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { WidgetLibraryPage } from "./agent/WidgetLibrary";
import { setTranscriptOwner } from "./agent/transcriptCache";
import { pushedWatch, requestWatchJump } from "./agent/watchJump";
import { type Principal, type SearchResult, api, setUnauthorizedHandler } from "./api/client";
import { closeTopModalLayer, useModalLayerCount } from "./backLayers";
import { notificationTarget } from "./cameraMotion";
import { type CardNav, climb, openFrom, pickTile } from "./cardNav";
import { CastFloat } from "./components/CastFloat";
import { EditLayer } from "./components/EditLayer";
import { Launcher, type LauncherTarget } from "./components/Launcher";
import { MoveDomainSheet } from "./components/MoveDomainSheet";
import { ScreenErrorBoundary } from "./components/ScreenErrorBoundary";
import { Settle } from "./components/Settle";
import { TopBar } from "./components/TopBar";
import { WatchFloat } from "./components/WatchFloat";
import { setEngineNavigator, useEnginePolling } from "./engineState";
import { closeHomeBackLayer, useHomeBackDepth } from "./homeBack";
import { setLastValueOwner } from "./lastValue";
import { clearMediaCache, mediaCacheSignedIn } from "./mediaCacheClient";
import { type MapIntent, setMapOpener } from "./minecraftMapNav";
import { setSongOpener } from "./musicSongNav";
import { type OpenTarget, useNativeOpen } from "./nativeOpen";
import { useNoteActions } from "./notes/useNoteActions";
import { type StreamAttachment, type StreamItem, useNotes } from "./notes/useNotes";
import { useNotificationLinks } from "./notificationLinks";
import { SEND_PATH } from "./panelNotice";
import { loadPublicOrigin } from "./publicOrigin";
import { AutomationsScreen } from "./screens/AutomationsScreen";
import { CalendarScreen } from "./screens/CalendarScreen";
import { CamerasScreen } from "./screens/CamerasScreen";
import { CardsScreen } from "./screens/CardsScreen";
import { CastScreen } from "./screens/CastScreen";
import { CoderScreen } from "./screens/CoderScreen";
import { ControlScreen } from "./screens/ControlScreen";
import { DataScreen } from "./screens/DataScreen";
import { type DeviceCategory, DeviceSettingsScreen } from "./screens/DeviceSettingsScreen";
import { DrillsScreen } from "./screens/DrillsScreen";
import { EntityListScreen } from "./screens/EntityListScreen";
import { EntityScreen } from "./screens/EntityScreen";
import { FOOD_SHORTCUT_PATH, FoodScreen } from "./screens/FoodScreen";
import { GraphScreen } from "./screens/GraphScreen";
import { GrowbotScreen } from "./screens/GrowbotScreen";
import { HomeNetworkScreen } from "./screens/HomeNetworkScreen";
import { type ComposeHandoff, HomeScreen, type OpenSessionAsk } from "./screens/HomeScreen";
import { ImageScreen } from "./screens/ImageScreen";
import { IntakeLinksScreen } from "./screens/IntakeLinksScreen";
import { JShareScreen } from "./screens/JShareScreen";
import { JlaunchScreen } from "./screens/JlaunchScreen";
import { JmoltScreen } from "./screens/JmoltScreen";
import { JpanelScreen } from "./screens/JpanelScreen";
import { LLMSettingsScreen } from "./screens/LLMSettingsScreen";
import { ListDetailScreen } from "./screens/ListDetailScreen";
import { ListsScreen } from "./screens/ListsScreen";
import { LocationScreen } from "./screens/LocationScreen";
import { LoginScreen } from "./screens/LoginScreen";
import { MinecraftScreen } from "./screens/MinecraftScreen";
import { MusicScreen } from "./screens/MusicScreen";
import {
  NoteScreen,
  type NoteViewSource,
  noteViewFromItem,
  noteViewFromSearch,
} from "./screens/NoteScreen";
import { OpsScreen } from "./screens/OpsScreen";
import { PuppetsScreen } from "./screens/PuppetsScreen";
import { RadioScreen } from "./screens/RadioScreen";
import { ResearchDetailScreen } from "./screens/ResearchDetailScreen";
import { type ResearchKind, ResearchScreen } from "./screens/ResearchScreen";
import { ReviewScreen } from "./screens/ReviewScreen";
import { RunsScreen } from "./screens/RunsScreen";
import { SearchScreen } from "./screens/SearchScreen";
import { type ServerCategory, ServerSettingsScreen } from "./screens/ServerSettingsScreen";
import { TalkScreen } from "./screens/TalkScreen";
import { TasksScreen } from "./screens/TasksScreen";
import { TURN_FROM_CALL, VitalsScreen } from "./screens/VitalsScreen";
import { VoiceScreen } from "./screens/VoiceScreen";
import { WikiLandingScreen } from "./screens/WikiLandingScreen";
import { WikiScreen } from "./screens/WikiScreen";
import {
  CAMERA_SETTINGS,
  GROWBOT_SETTINGS,
  type SettingsLink,
  gmailReturn,
  panelSettings,
} from "./settingsLinks";
import { retryThemesWhenBack, syncOwnThemes } from "./themeSync";
import { useBackGesture } from "./useBackGesture";

// The RPG (rules engine screens, dice, sheets) is the largest screen by far; loading it on
// open keeps the main bundle under the service worker's 2 MiB precache limit.
const RpgScreen = lazy(() => import("./screens/RpgScreen").then((m) => ({ default: m.RpgScreen })));

type Session =
  | { status: "loading" }
  | { status: "anonymous" }
  | { status: "in"; principal: Principal };

type Card =
  | "ops"
  | "automations"
  | "tasks"
  | "data"
  | "server-settings"
  | "device-settings"
  | "llm-settings"
  | "search"
  | "research"
  | "review"
  | "entities"
  | "lists"
  | "calendar"
  | "graph"
  | "location"
  | "wiki"
  | "image"
  | "music"
  | "radio"
  | "intake"
  | "petcontrol"
  | "jpanel"
  | "growbot"
  | "cast"
  | "puppets"
  | "voice"
  | "homenet"
  | "cameras"
  | "drills"
  | "rpg"
  | "endpoints"
  | "coder"
  | "jlaunch"
  | "jmolt"
  | "minecraft"
  | "jshare"
  | "cards"
  | "food"
  | "vitals"
  | "widgets";

// Automations, Tasks, Image, Radio and Coder bring their own full-screen overlay (own
// back bar + slide-in), so they render outside the shared subscreen TopBar wrapper —
// hence no entry here. Every Card that uses the wrapper needs a title.
const SCREEN_TITLES: Record<
  Exclude<
    Card,
    | "automations"
    | "tasks"
    | "image"
    | "music"
    | "radio"
    | "coder"
    | "jlaunch"
    | "petcontrol"
    | "jpanel"
    | "endpoints"
    | "food"
    | "widgets"
  >,
  string
> = {
  ops: "Ops",
  vitals: "Box vitals",
  data: "Data",
  "server-settings": "Server settings",
  "device-settings": "Device settings",
  "llm-settings": "LLM Settings",
  search: "Search",
  research: "Research Library",
  review: "Review",
  entities: "Entities",
  lists: "Lists",
  calendar: "Calendar",
  graph: "Map",
  location: "Location",
  wiki: "Wiki",
  intake: "Intake Links",
  jmolt: "jmolt",
  minecraft: "Minecraft",
  growbot: "GrowBot",
  cast: "Cast",
  puppets: "Puppets",
  voice: "Voice",
  homenet: "Home network",
  cameras: "Cameras",
  drills: "Drills",
  rpg: "RPG",
  jshare: "JShare",
  cards: "Card values",
};

const CARD_EXIT_MS = 150;

// Cards that bring their own full-screen overlay (own back bar + slide), so leaving one
// has no subscreen exit to play.
const OVERLAY_CARDS: ReadonlySet<Card> = new Set<Card>([
  "automations",
  "tasks",
  "image",
  "music",
  "radio",
  "coder",
  "jlaunch",
  "petcontrol",
  "jpanel",
  "endpoints",
  "food",
  "widgets",
]);

/** Where back from a chat a card handed a session to climbs to. */
interface SessionReturn {
  card: Card;
  trail: Card[];
  launcher: boolean;
}

export function App() {
  const [session, setSession] = useState<Session>({ status: "loading" });
  // `/panel/send` — the launcher shortcut, the share target and an iPhone home-screen icon —
  // opens jpanel straight into Send to panel; `?shared=1` when a photo was shared to it.
  const [panelSend] = useState(() =>
    window.location.pathname === SEND_PATH
      ? { shared: new URLSearchParams(window.location.search).has("shared") }
      : undefined,
  );
  // `/food/camera` — the home-screen "JHealth" shortcut — opens JHealth ready to photograph.
  const [foodCue, setFoodCue] = useState(() => window.location.pathname === FOOD_SHORTCUT_PATH);
  const [card, setCard] = useState<Card | null>(panelSend ? "jpanel" : foodCue ? "food" : null);
  // The cards a card was opened from (Ops → Minecraft, Drills → LLM Settings, any card's
  // vitals chart): back pops this before it closes the card, so it returns to where you
  // came from. Picking a launcher tile starts it fresh.
  const [cardTrail, setCardTrail] = useState<Card[]>([]);
  // The shortcut's address is spent once Food has opened on it: a reload, or Food opened again
  // later, is an ordinary visit.
  useEffect(() => {
    if (foodCue && window.location.pathname === FOOD_SHORTCUT_PATH) {
      window.history.replaceState(window.history.state, "", "/");
    }
    if (foodCue && card !== "food") setFoodCue(false);
  }, [foodCue, card]);
  // A chat's map card asked for the full map: Minecraft opens and pushes it on that spot.
  const [minecraftMap, setMinecraftMap] = useState<MapIntent | null>(null);
  const clearMinecraftMap = useCallback(() => setMinecraftMap(null), []);
  // A chat song card's track, opened on its page as the Music screen comes up.
  const [musicSong, setMusicSong] = useState<string | null>(null);
  const clearMusicSong = useCallback(() => setMusicSong(null), []);
  // A settings screen opened by another screen's link opens on that category.
  const [serverCategory, setServerCategory] = useState<ServerCategory | undefined>();
  const [deviceCategory, setDeviceCategory] = useState<DeviceCategory | undefined>();
  // With Desk panels: the panel whose Notices a turned-away notice sent the owner to.
  const [devicePanel, setDevicePanel] = useState<string | undefined>();
  // jpanel's Flash tab recognized a Pico and handed it over: GrowBot opens on Add a robot.
  const [growbotAdd, setGrowbotAdd] = useState(false);
  const clearGrowbotAdd = useCallback(() => setGrowbotAdd(false), []);
  const [cardClosing, setCardClosing] = useState(false);
  const cardExitTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const [launcherOpen, setLauncherOpen] = useState(false);
  // The launcher's arrange mode is its own back layer, as on an Android home screen.
  const [launcherEditing, setLauncherEditing] = useState(false);
  // Which turn's detail level is open on the vitals card. Held here, not inside the
  // screen, so closeTopLayer and the platform back gesture climb it like every other
  // stacked layer instead of closing the whole card from under it.
  const [vitalsTurn, setVitalsTurn] = useState<string | null>(null);
  // The Runs surface stacks one layer above Automations: Automations' "All runs"
  // drill-through opens it, and its own back bar closes it back to Automations.
  const [runsOpen, setRunsOpen] = useState(false);
  // A calendar action (reschedule/cancel/ask) hands a prompt to the Full Brain
  // composer: close the card, then HomeScreen flips to Full Brain and seeds it.
  const [compose, setCompose] = useState<ComposeHandoff | null>(null);
  const clearCompose = useCallback(() => setCompose(null), []);
  // A Tasks run → open its session in Full Brain: close the card, hand the id +
  // persona to HomeScreen, which flips to the right tab and opens it.
  const [openSession, setOpenSession] = useState<OpenSessionAsk | null>(null);
  const clearOpenSession = useCallback(() => setOpenSession(null), []);
  // A session opened from a self-contained card (Tasks) drops that card to reveal
  // the chat on home — leaving nothing in the layer stack to pop. Remember the card
  // so the back gesture climbs back to it instead of exiting the app.
  const [sessionBackTo, setSessionBackToState] = useState<SessionReturn | null>(null);
  // The note view is its own tree layer above home AND above search results.
  const [noteView, setNoteView] = useState<NoteViewSource | null>(null);
  // A note's CONVERSATION, handed to HomeScreen to load on the Entry surface — the review
  // inbox's notes row, and a note screen's own door back into its thread.
  const [noteThread, setNoteThread] = useState<string | null>(null);
  const clearNoteThread = useCallback(() => setNoteThread(null), []);
  const [noteClosing, setNoteClosing] = useState(false);
  // The entity page stacks one layer above the note view (analysis chips).
  const [entityView, setEntityView] = useState<string | null>(null);
  const [entityClosing, setEntityClosing] = useState(false);
  // A list's checklist is its own layer above the Lists grid; `listsKey` remounts
  // the grid on close so its card previews/counts reflect any edits.
  const [listView, setListView] = useState<string | null>(null);
  const [listsKey, setListsKey] = useState(0);
  // The wiki reader stacks above the wiki landing (and above Search, when a wiki
  // hit is tapped there) — its own layer, like the entity page.
  const [wikiArticle, setWikiArticle] = useState<string | null>(null);
  const [talkArticle, setTalkArticle] = useState<string | null>(null);
  const [wikiClosing, setWikiClosing] = useState(false);
  // The Research Library detail (a report or a video) stacks one layer above the
  // Research list card, like the wiki reader over its landing.
  const [researchDetail, setResearchDetail] = useState<{ kind: ResearchKind; id: string } | null>(
    null,
  );

  // The bare home stream is on screen only when no card, launcher, or stacked
  // reading layer covers it; while it's buried behind one there's no reason to
  // keep polling the list (the outbox still flushes on reconnect from anywhere).
  const homeVisible =
    card === null &&
    !launcherOpen &&
    noteView === null &&
    entityView === null &&
    wikiArticle === null &&
    talkArticle === null &&
    listView === null &&
    researchDetail === null &&
    !runsOpen;

  // Lives at the app level so its state (and the outbox) survives every
  // sub-screen; `homeVisible` gates the list poll to when the stream is shown.
  const notes = useNotes(session.status === "in", homeVisible);
  const actions = useNoteActions(notes);

  // Any 401 from the API means the cookie expired or was revoked.
  useEffect(() => {
    setUnauthorizedHandler(() => {
      // An expired or revoked session takes this device's cached photos and files with it.
      void clearMediaCache();
      setSession({ status: "anonymous" });
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    api
      .me()
      .then((principal) => setSession({ status: "in", principal }))
      .catch(() => setSession({ status: "anonymous" }));
  }, []);

  const principalId = session.status === "in" ? session.principal.principal_id : "";
  // Before any child's effect opens a chat (they run before this component's own effects):
  // saved chat copies are kept per principal, and none is read until one is known.
  setTranscriptOwner(principalId || null);
  setLastValueOwner(principalId || null);
  useEffect(() => {
    if (principalId) void mediaCacheSignedIn(principalId);
  }, [principalId]);

  // A tapped notification: a motion alert opens its event over the camera wall, a woken
  // jerv's line its Camera alerts chat. It arrives as the page's address on a cold start
  // (`?notify=camera_motion&ref=<event>`) or through `window.__jbrainNotification` from a host
  // that is already showing the app; either is handled once signed in.
  const [cameraEvent, setCameraEvent] = useState<string | null>(null);
  // A task to open on the Tasks card, from a watched device's page on Home network.
  const [taskToOpen, setTaskToOpen] = useState<string | null>(null);
  const clearTaskToOpen = useCallback(() => setTaskToOpen(null), []);
  const clearCameraEvent = useCallback(() => setCameraEvent(null), []);
  const [cameraPackage, setCameraPackage] = useState<string | null>(null);
  const clearCameraPackage = useCallback(() => setCameraPackage(null), []);
  // A conversation at the door opens that camera's live view (DOOR_TALK_PLAN.md A4).
  const [cameraDoor, setCameraDoor] = useState<{ camera: string; talk: string } | null>(null);
  const clearCameraDoor = useCallback(() => setCameraDoor(null), []);
  const openNotification = useRef<(kind: string, ref: string) => boolean>(() => false);
  openNotification.current = (kind, ref) => {
    const to = notificationTarget(kind, ref);
    if (!to) return false;
    setSessionBackTo(null);
    if ("event" in to) {
      setCameraEvent(to.event);
      applyNav({ card: "cameras", trail: [], launcher: false });
    } else if ("package" in to) {
      setCameraPackage(to.package);
      applyNav({ card: "cameras", trail: [], launcher: false });
    } else if ("door" in to) {
      setCameraDoor(to.door);
      applyNav({ card: "cameras", trail: [], launcher: false });
    } else {
      dropToHome();
      setOpenSession({ id: to.session, agent: "jerv" });
    }
    return true;
  };
  useNotificationLinks(session.status === "in", openNotification);

  // The public address share links start with; owner-only, so a member session skips it.
  const isOwner = session.status === "in" && session.principal.kind === "owner";
  useEffect(() => {
    if (isOwner) void loadPublicOrigin(api.publicUrl);
  }, [isOwner]);

  // Keep the owner's display timezone in sync with this device's zone, so the
  // agent's server-rendered time prose matches the client-localized cards. Only
  // PUTs on a change, and a best-effort failure is harmless (server falls back
  // to UTC). Re-detect zone could change if the device travels.
  useEffect(() => {
    if (session.status !== "in") return;
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (!zone) return;
    let stale = false;
    api
      .getSettings()
      .then((s) => {
        if (!stale && s.owner_timezone !== zone) {
          return api.updateSettings({ owner_timezone: zone });
        }
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, [session.status]);

  // The owner's own themes are made on any phone; pick up what another one saved. The cache
  // in theme.ts painted first, so this only matters when something changed.
  useEffect(() => {
    if (!isOwner) return;
    void syncOwnThemes();
    return retryThemesWhenBack();
  }, [isOwner]);

  async function logout() {
    try {
      await api.logout();
    } catch {
      // Even if the server call fails the local session is done.
    }
    setCard(null);
    setCardTrail([]);
    setLauncherOpen(false);
    setRunsOpen(false);
    setNoteView(null);
    setEntityView(null);
    setListView(null);
    setWikiArticle(null);
    setTalkArticle(null);
    setResearchDetail(null);
    setSession({ status: "anonymous" });
  }

  /** Remember the card a session handoff dropped, with the launcher and trail beneath it,
   * so back from the chat climbs back through exactly what was there. */
  function setSessionBackTo(back: Card | null) {
    setSessionBackToState(
      back === null ? null : { card: back, trail: cardTrail, launcher: launcherOpen },
    );
  }

  const nav: CardNav<Card> = { card, trail: cardTrail, launcher: launcherOpen };
  function applyNav(next: CardNav<Card>) {
    if (cardExitTimer.current !== undefined) clearTimeout(cardExitTimer.current);
    cardExitTimer.current = undefined;
    setCardClosing(false);
    // The vitals turn detail belongs to the vitals card; it never outlives it.
    if (next.card !== "vitals") setVitalsTurn(null);
    setCard(next.card);
    setCardTrail(next.trail);
    setLauncherOpen(next.launcher);
  }

  /** Point the settings card a link opens at its category. */
  function landSettings(link: SettingsLink) {
    if (link.card === "server-settings") setServerCategory(link.category);
    else {
      setDeviceCategory(link.category);
      setDevicePanel(link.panel);
    }
  }

  function navigate(target: LauncherTarget) {
    setServerCategory(undefined);
    setDeviceCategory(undefined);
    setDevicePanel(undefined);
    // Picking a new card abandons any "return to the session's source card" intent.
    setSessionBackTo(null);
    // The launcher stays open beneath the card, so leaving the card lands back on the grid
    // it was picked from (owner, 2026-12-10; this reverses the 2026-11-14 ruling that
    // closed the launcher on a pick).
    applyNav(pickTile(nav, target));
  }

  /** Drop every card and the launcher to reveal the home chat (a session or compose
   * handoff). The trail goes too: what returns there is the handoff's own return marker. */
  function dropToHome() {
    applyNav({ card: null, trail: [], launcher: false });
  }

  /** Open a card from inside another card: back returns to the one it was opened from. */
  function openCard(next: Card) {
    applyNav(openFrom(nav, next));
  }
  // The engine banner's navigator and the map opener are registered once; they reach the
  // latest of these through refs.
  const openCardRef = useRef(openCard);
  openCardRef.current = openCard;
  const applyNavRef = useRef(applyNav);
  applyNavRef.current = applyNav;

  /** Climb one level from a card: back to the card it was opened from, else close it to
   * what lies beneath (the launcher it was picked from, or home). */
  function climbFromCard() {
    const next = climb(nav);
    // Back to the card this one was opened from, or out of a self-contained overlay (it
    // brings its own slide): no subscreen exit to play.
    if (next.card !== null || (card !== null && OVERLAY_CARDS.has(card))) {
      return applyNav(next);
    }
    setVitalsTurn(null);
    closeCardToLauncher();
  }

  // Automations drops any open Runs layer as it goes.
  function closeAutomations() {
    setRunsOpen(false);
    climbFromCard();
  }

  function reducedMotion(): boolean {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  // The card sinks away, revealing what is beneath: the launcher it was picked from, or
  // home when it was opened from there.
  function closeCardToLauncher() {
    if (reducedMotion()) {
      setCard(null);
      return;
    }
    if (cardExitTimer.current !== undefined) return finishCardClose();
    setCardClosing(true);
    cardExitTimer.current = setTimeout(finishCardClose, CARD_EXIT_MS);
  }

  /** End a card's exit now: its timer fires, a second back arrives mid-slide, or another
   * card opens before the slide is done (which must not be closed by the old timer). */
  function finishCardClose() {
    if (cardExitTimer.current !== undefined) clearTimeout(cardExitTimer.current);
    cardExitTimer.current = undefined;
    setCardClosing(false);
    setCard(null);
  }

  function closeNoteView() {
    if (reducedMotion()) {
      setNoteView(null);
      return;
    }
    setNoteClosing(true);
    setTimeout(() => {
      setNoteClosing(false);
      setNoteView(null);
    }, CARD_EXIT_MS);
  }

  function closeEntityView() {
    if (reducedMotion()) {
      setEntityView(null);
      return;
    }
    setEntityClosing(true);
    setTimeout(() => {
      setEntityClosing(false);
      setEntityView(null);
    }, CARD_EXIT_MS);
  }

  function closeWikiArticle() {
    if (reducedMotion()) {
      setWikiArticle(null);
      return;
    }
    setWikiClosing(true);
    setTimeout(() => {
      setWikiClosing(false);
      setWikiArticle(null);
    }, CARD_EXIT_MS);
  }

  // The Talk board stacks above the reader; jumping to the article closes Talk and opens it.
  function openArticleFromTalk(id: string) {
    setTalkArticle(null);
    setWikiArticle(id);
  }

  function openNoteFromStream(item: StreamItem) {
    setNoteView(noteViewFromItem(item));
  }

  function openNoteFromSearch(result: SearchResult) {
    setNoteView(noteViewFromSearch(result));
  }

  // Entity-page mention tap: open the note view beneath if the note is
  // reachable; otherwise stay put — the snippet is already on screen.
  async function openNoteFromEntity(noteId: string) {
    const item = await notes.fetchById(noteId);
    if (item === null) return;
    setNoteView(noteViewFromItem(item));
    closeEntityView();
  }

  // A Full Brain source card (Worked block) opens the cited note over the chat.
  async function openNoteById(noteId: string) {
    const item = await notes.fetchById(noteId);
    if (item !== null) setNoteView(noteViewFromItem(item));
  }

  /** Open a note's CONVERSATION: drop every reading layer and card covering home, then
   * hand the note to HomeScreen, which loads its thread into the Entry surface (the
   * owner's ruling of 2026-09-14 — a note conversation is loaded in the main view, not in
   * a layer above it). */
  function openNoteConversation(noteId: string) {
    // Leave a return marker for the card this drops (the review inbox, Search), the same
    // one a Tasks session handoff leaves: back then climbs conversation → notes list →
    // that card, instead of ending on home with the list the owner came from gone.
    if (card !== null) setSessionBackTo(card);
    setNoteView(null);
    dropToHome();
    setNoteThread(noteId);
  }

  // "Open in jerv conversation" from the Research Library: drop the detail + list card +
  // launcher to reveal home, then seed the owner's current Research (jerv) chat — the
  // agent that produced these artifacts — with a reference to the item.
  function openInJerv(text: string) {
    setResearchDetail(null);
    dropToHome();
    setCompose({ text, mode: "research" });
  }

  // Editing is a full-screen layer over wherever you are; underlying
  // layers stay put and the saved body is reflected into an open note view.
  function startEditFromNoteView(
    id: string,
    body: string,
    domain: string,
    createdAt: Date,
    attachments: StreamAttachment[],
  ) {
    actions.startEdit({ id, body, domain, createdAt, attachments });
  }

  async function saveEdit(body: string) {
    const id = actions.editing?.id;
    await actions.submitEdit(body);
    if (id !== undefined) {
      setNoteView((v) => (v !== null && v.id === id ? { ...v, body } : v));
    }
  }

  // Attachment changes from the editor's paperclip or the note view's
  // Attachments tab both land here, so an open note view stays in step.
  // Search-opened views carry attachments: null (unknown); those skip the
  // patch and re-resolve the full note instead.
  async function addAttachmentTo(noteId: string, file: File): Promise<StreamAttachment> {
    const added = await notes.addAttachment(noteId, file);
    setNoteView((v) =>
      v !== null && v.id === noteId && v.attachments !== null
        ? {
            ...v,
            attachments: [...v.attachments, added],
            attachmentCount: v.attachmentCount + 1,
          }
        : v,
    );
    return added;
  }

  async function removeAttachmentFrom(attachmentId: string): Promise<void> {
    await notes.removeAttachment(attachmentId);
    setNoteView((v) =>
      v?.attachments?.some((a) => a.id === attachmentId)
        ? {
            ...v,
            attachments: (v.attachments ?? []).filter((a) => a.id !== attachmentId),
            attachmentCount: Math.max(0, v.attachmentCount - 1),
          }
        : v,
    );
  }

  // Navigation is a tree: home → (swipe up) → launcher → (tap) → card screen. Every level,
  // the launcher included, climbs by its chevron or ✕ or the platform back gesture, never a
  // swipe down, so a drag that starts at the top of a page (a scroll, a map pan, a slider)
  // can't drop the owner out of it (owner, 2026-12-14; the launcher's own 2026-12-23).
  //
  // The platform back gesture climbs one level, like the chevron: close
  // the topmost open layer, in the same z-order the overlays render. Sheets
  // (and any future <Dialog>) self-register in the shared back-layer stack and
  // render above every screen, so they count via `modalDepth` and close first;
  // the move sheet is one of them. The edit layer is a full screen, so it stays
  // an explicit term here.
  const modalDepth = useModalLayerCount();
  // The home surface's own open layers (Full Brain Sessions/Artifacts panel, an open
  // Proposal) — counted so the back gesture climbs them before it reaches the bare chat.
  const homeDepth = useHomeBackDepth();
  const overlayDepth =
    modalDepth +
    homeDepth +
    (actions.editing !== null ? 1 : 0) +
    (talkArticle !== null ? 1 : 0) +
    (wikiArticle !== null ? 1 : 0) +
    (entityView !== null ? 1 : 0) +
    (noteView !== null ? 1 : 0) +
    (listView !== null ? 1 : 0) +
    (researchDetail !== null ? 1 : 0) +
    (runsOpen ? 1 : 0) +
    (card === "vitals" && vitalsTurn !== null ? 1 : 0) +
    (card === "vitals" && vitalsTurn?.includes(TURN_FROM_CALL) ? 1 : 0) +
    (card !== null && !cardClosing ? 1 : 0) +
    (launcherOpen ? 1 : 0) +
    (launcherOpen && launcherEditing ? 1 : 0) +
    (sessionBackTo !== null ? 1 : 0);

  function closeTopLayer() {
    // Sheets/dialogs render above every screen, so pop the topmost one first;
    // its own onClose (e.g. cancelMove) clears the owning state as it unmounts.
    if (closeTopModalLayer()) return;
    if (actions.editing !== null) return actions.cancelEdit();
    // The Talk board stacks above the reader (opened from it), so it climbs off first.
    if (talkArticle !== null) return setTalkArticle(null);
    // The wiki reader is the topmost reading layer (opened from the landing or a
    // search hit), so it climbs off before the entity/note/card layers beneath.
    if (wikiArticle !== null) return closeWikiArticle();
    if (entityView !== null) return closeEntityView();
    if (noteView !== null) return closeNoteView();
    if (listView !== null) {
      setListView(null);
      setListsKey((k) => k + 1);
      return;
    }
    // The Research detail stacks above the Research list card, so it climbs off first.
    if (researchDetail !== null) return setResearchDetail(null);
    // Runs stacks above Automations, so it climbs off first.
    if (runsOpen) return setRunsOpen(false);
    if (card === "automations") return closeAutomations();
    // The vitals turn detail is a layer above its card, so it climbs off first.
    // A turn opened from a call's page climbs back to that call, then to level 1.
    if (card === "vitals" && vitalsTurn !== null) {
      const at = vitalsTurn.lastIndexOf(TURN_FROM_CALL);
      return setVitalsTurn(at > 0 ? vitalsTurn.slice(0, at) : null);
    }
    // A card mid-exit is already gone as far as back is concerned: finish it and climb on.
    if (card !== null && cardClosing) finishCardClose();
    else if (card !== null) return climbFromCard();
    // Back leaves the launcher's arrange mode before it closes the launcher.
    if (launcherOpen && launcherEditing) return setLauncherEditing(false);
    // Drops the depth immediately; the launcher plays its retreat off `open`.
    if (launcherOpen) return setLauncherOpen(false);
    // The home conversation surface is beneath everything above, so its own layers (an
    // open Proposal, then the Sessions/Artifacts panel) climb off only once nothing
    // higher remains — and before the Tasks return, since they sit atop that chat.
    if (closeHomeBackLayer()) return;
    // A session opened from Tasks dropped its card to reveal the chat — climb back
    // to that card rather than letting the platform back gesture exit the app.
    if (sessionBackTo !== null) {
      const back = sessionBackTo;
      setSessionBackToState(null);
      setCardTrail(back.trail);
      setLauncherOpen(back.launcher);
      return setCard(back.card);
    }
  }

  useBackGesture(overlayDepth, closeTopLayer);

  // A notification tap from the native app: whatever was on screen gives way to its
  // target, so back from it lands home rather than on a card the owner never opened.
  // Only the latest tap's persona lookup may open a chat: an older one landing late would
  // pull the owner away from where the newer tap took them.
  const tapSeq = useRef(0);
  function openFromNotification(target: OpenTarget) {
    const seq = ++tapSeq.current;
    setServerCategory(undefined);
    setDeviceCategory(undefined);
    setDevicePanel(undefined);
    setSessionBackTo(null);
    setRunsOpen(false);
    setNoteView(null);
    setEntityView(null);
    setListView(null);
    setWikiArticle(null);
    setTalkArticle(null);
    setResearchDetail(null);
    if (target.kind === "chat") {
      dropToHome();
      // The tap carries no persona: one chat's read does, not the whole list's, which takes
      // seconds once chats number in the thousands. jerv is every reply's default host, so a
      // miss (or a failed read) still opens the chat.
      const read = api.getSession(target.id).catch(() => null);
      void read.then((chat) => {
        if (seq !== tapSeq.current) return;
        setOpenSession({ id: target.id, agent: chat?.agent ?? "jerv", session: chat });
      });
      // A watch's push opens its chat at the watch: the tap names only the chat, so it is the
      // chat's watch whose push is newer than anything else said there. The jump waits for the
      // receipt to draw, so it may land after the chat is open.
      void Promise.all([read, api.boxWatches().catch(() => null)]).then(([chat, box]) => {
        if (seq !== tapSeq.current) return;
        const pushed = pushedWatch(box?.watches ?? [], target.id, chat?.last_active_at);
        if (pushed) requestWatchJump(target.id, pushed);
      });
      return;
    }
    const next: Card | null =
      target.kind === "task" ? "tasks" : target.kind === "camera" ? "cameras" : target.screen;
    applyNav({ card: next, trail: [], launcher: false });
  }
  useNativeOpen(session.status === "in", openFromNotification);

  // Gmail's Connect flow returns to /settings?gmail=…: it lands on Server settings →
  // Connections, which reads the outcome off the address and clears it.
  const signedIn = session.status === "in";
  useEffect(() => {
    const link = signedIn ? gmailReturn(window.location.search) : null;
    if (link?.card !== "server-settings") return;
    setServerCategory(link.category);
    applyNavRef.current({ card: link.card, trail: [], launcher: false });
  }, [signedIn]);

  // The engine banner under every top bar reads one shared store; the shell keeps it fed
  // (idle beat, fast while a switch runs) and tells it how to reach Ops and LLM Settings.
  useEnginePolling(session.status === "in");
  useEffect(() => {
    setEngineNavigator({
      ops: () => {
        setSessionBackToState(null);
        openCardRef.current("ops");
      },
      models: () => {
        setSessionBackToState(null);
        openCardRef.current("llm-settings");
      },
    });
    return () => setEngineNavigator(null);
  }, []);

  // A Minecraft_Dave map card opens the full map over the chat; Back climbs to the
  // Minecraft screen, then back to the chat (the card closes to what was under it).
  useEffect(() => {
    setMapOpener((intent) => {
      applyNavRef.current({ card: "minecraft", trail: [], launcher: false });
      setMinecraftMap(intent);
    });
    return () => setMapOpener(null);
  }, []);

  // A chat song card opens its song page over the chat, whether or not the song is in the
  // library; Back closes the Music screen to the chat again.
  useEffect(() => {
    setSongOpener((musicId) => {
      applyNavRef.current({ card: "music", trail: [], launcher: false });
      setMusicSong(musicId);
    });
    return () => setSongOpener(null);
  }, []);

  if (session.status === "loading") {
    return <main className="centered muted">Loading…</main>;
  }

  if (session.status === "anonymous") {
    return <LoginScreen onLogin={(principal) => setSession({ status: "in", principal })} />;
  }

  return (
    <div className="shell">
      {/* The home top bar lives inside HomeScreen so it can swap the wordmark for
          the active Full Brain session; sub-screen overlays bring their own. */}
      {/* Home stays mounted so stream scroll position survives sub-screens. */}
      <div className={`screen-home${card === null && !launcherOpen ? "" : " screen-hidden"}`}>
        <HomeScreen
          onScreen={card === null && !launcherOpen}
          notes={notes}
          actions={actions}
          onOpenNote={openNoteFromStream}
          onOpenNoteById={(noteId) => void openNoteById(noteId)}
          onOpenEntity={setEntityView}
          onOpenSearch={() => openCard("search")}
          onOpenLauncher={() => setLauncherOpen(true)}
          onOpenRadio={() => openCard("radio")}
          onOpenVitals={() => openCard("vitals")}
          compose={compose}
          onComposeConsumed={clearCompose}
          openSession={openSession}
          onOpenSessionConsumed={clearOpenSession}
          openNoteThread={noteThread}
          onOpenNoteThreadConsumed={clearNoteThread}
        />
      </div>

      <Launcher
        open={launcherOpen}
        active={card === null}
        onClose={() => setLauncherOpen(false)}
        onNavigate={navigate}
        editing={launcherEditing}
        onEditingChange={setLauncherEditing}
      />

      {/* Automations is a self-contained full-screen overlay (its own back bar +
          slide-in), rendered below — it skips the shared subscreen TopBar. */}
      {card !== null &&
        card !== "automations" &&
        card !== "tasks" &&
        card !== "image" &&
        card !== "music" &&
        card !== "radio" &&
        card !== "petcontrol" &&
        card !== "jpanel" &&
        card !== "endpoints" &&
        card !== "widgets" &&
        card !== "coder" &&
        card !== "jlaunch" &&
        card !== "food" && (
          <div className={`subscreen${cardClosing ? " subscreen-closing" : ""}`}>
            <TopBar
              title={SCREEN_TITLES[card]}
              // The chevron is the back gesture made visible: it climbs one level (an RPG
              // game to its campaign, a card to the launcher it was picked from), never
              // straight home past the screens the owner came through (owner, 2026-12-10).
              onBack={closeTopLayer}
              syncStatus={notes.syncStatus}
              onOpenVitals={card === "vitals" ? undefined : () => openCard("vitals")}
            />
            {/* The top bar shows at once; the screen under it once its first reads are in,
                so it doesn't draw half a menu and then shove rows down as values land. */}
            <Settle key={card} className="settle-fill">
              {card === "ops" && (
                <main className="screen-body">
                  <OpsScreen
                    onOpenMinecraft={() => openCard("minecraft")}
                    onOpenGrowbot={() => openCard("growbot")}
                  />
                </main>
              )}
              {card === "vitals" && (
                <VitalsScreen selectedTurnId={vitalsTurn} onSelectTurn={setVitalsTurn} />
              )}
              {card === "server-settings" && (
                <ServerSettingsScreen initialCategory={serverCategory} />
              )}
              {card === "device-settings" && (
                <DeviceSettingsScreen
                  initialCategory={deviceCategory}
                  initialPanel={devicePanel}
                  deviceLabel={session.principal.label}
                  onLogout={() => void logout()}
                />
              )}
              {card === "llm-settings" && <LLMSettingsScreen />}
              {card === "data" && <DataScreen />}
              {card === "cast" && <CastScreen />}
              {card === "puppets" && <PuppetsScreen />}
              {card === "voice" && <VoiceScreen onOpen={openCard} />}
              {card === "homenet" && (
                <HomeNetworkScreen
                  onOpenTask={(id) => {
                    setTaskToOpen(id);
                    openCard("tasks");
                  }}
                />
              )}
              {card === "cameras" && (
                <CamerasScreen
                  openEvent={cameraEvent}
                  onOpenEventDone={clearCameraEvent}
                  openPackage={cameraPackage}
                  onOpenPackageDone={clearCameraPackage}
                  openDoor={cameraDoor}
                  onOpenDoorDone={clearCameraDoor}
                  onOpenSession={(sessionId) => {
                    // Only jerv steers the cameras, so every chat in the log is jerv's.
                    dropToHome();
                    setSessionBackTo("cameras");
                    setOpenSession({ id: sessionId, agent: "jerv" });
                  }}
                  onOpenTasks={() => openCard("tasks")}
                  onOpenSettings={() => {
                    landSettings(CAMERA_SETTINGS);
                    openCard(CAMERA_SETTINGS.card);
                  }}
                />
              )}
              {card === "drills" && <DrillsScreen onOpenModels={() => openCard("llm-settings")} />}
              {card === "rpg" && (
                <Suspense fallback={null}>
                  <RpgScreen />
                </Suspense>
              )}
              {card === "growbot" && (
                <GrowbotScreen
                  openAdd={growbotAdd}
                  onOpenAddConsumed={clearGrowbotAdd}
                  onOpenSettings={() => {
                    landSettings(GROWBOT_SETTINGS);
                    openCard(GROWBOT_SETTINGS.card);
                  }}
                />
              )}
              {card === "minecraft" && (
                <MinecraftScreen
                  openMap={minecraftMap}
                  onOpenMapConsumed={clearMinecraftMap}
                  onOpenSession={(sessionId, agent) => {
                    // Reveal the chat (not the launcher) and leave a return marker, so the
                    // back gesture climbs back to Minecraft — the Tasks handoff's shape.
                    dropToHome();
                    setSessionBackTo("minecraft");
                    setOpenSession({ id: sessionId, agent });
                  }}
                />
              )}
              {card === "search" && (
                <SearchScreen onOpenResult={openNoteFromSearch} onOpenWiki={setWikiArticle} />
              )}
              {/* The Research Library list; a row/⋯-View opens the detail layer above. */}
              {card === "research" && (
                <ResearchScreen
                  onOpen={(kind, id) => setResearchDetail({ kind, id })}
                  onOpenInJerv={openInJerv}
                />
              )}
              {/* The wiki landing: search-first rails over the article set; a row
              opens the reader layer above. */}
              {card === "wiki" && <WikiLandingScreen onOpenArticle={setWikiArticle} />}
              {card === "calendar" && (
                <CalendarScreen
                  onOpenNote={(noteId) => void openNoteById(noteId)}
                  onCompose={(text, appt) => {
                    dropToHome();
                    setCompose({ text, appt });
                  }}
                />
              )}
              {/* A notes-tab row REDIRECTS into its conversation (D4). ⟲ A row about a NOTE
              loads that note's conversation on the ENTRY surface (the owner's ruling of
              2026-09-14), so the card and launcher drop to reveal it. A row about no note
              (a staged `owner_prefs` approval) keeps the session handoff, leaving a return
              marker for the back gesture. */}
              {card === "review" && (
                <ReviewScreen
                  onOpenNote={openNoteConversation}
                  onOpenConversation={(sessionId, agent) => {
                    dropToHome();
                    setSessionBackTo("review");
                    setOpenSession({ id: sessionId, agent });
                  }}
                />
              )}
              {card === "intake" && <IntakeLinksScreen />}
              {/* Rows open the same entity layer the analysis chips use. */}
              {card === "entities" && <EntityListScreen onOpenEntity={setEntityView} />}
              {/* The graph Map drills into focus in place; the sheet opens the entity layer. */}
              {card === "graph" && <GraphScreen onOpenEntity={setEntityView} />}
              {/* Cards open the list detail layer; listsKey remounts on its close. */}
              {card === "lists" && <ListsScreen key={listsKey} onOpenList={setListView} />}
              {/* Owner-only location surface: Devices / Timeline / Map. */}
              {card === "location" && (
                <ScreenErrorBoundary name="Location">
                  <LocationScreen />
                </ScreenErrorBoundary>
              )}
              {/* jmolt's own screen: account, review queue, nightly schedule. */}
              {card === "jmolt" && <JmoltScreen />}
              {/* Public share links for uploaded files. */}
              {card === "jshare" && <JShareScreen />}
              {/* A stack of trading cards filmed, read and priced on the box. */}
              {card === "cards" && <CardsScreen />}
            </Settle>
          </div>
        )}

      {/* The Workflow launcher card opens Automations as a top-level surface; its
          "All runs" drill-through raises the Runs surface one layer above. */}
      {card === "automations" && (
        <Settle className="settle-layer">
          <AutomationsScreen onClose={closeAutomations} onOpenRuns={() => setRunsOpen(true)} />
        </Settle>
      )}
      {runsOpen && (
        <Settle className="settle-layer">
          <RunsScreen onClose={() => setRunsOpen(false)} />
        </Settle>
      )}

      {/* The image launcher is a self-contained full-screen overlay (its own tab strip
          under a back bar the shared TopBar can't carry), so it renders outside the shared
          subscreen wrapper. */}
      {card === "image" && (
        <Settle className="settle-layer">
          <ImageScreen
            onClose={climbFromCard}
            onOpenVitals={() => openCard("vitals")}
            syncStatus={notes.syncStatus}
          />
        </Settle>
      )}
      {/* Music is the image launcher's sibling: the same self-contained overlay. */}
      {card === "music" && (
        <Settle className="settle-layer">
          <MusicScreen
            onClose={climbFromCard}
            openSong={musicSong}
            onOpenSongConsumed={clearMusicSong}
            onOpenModels={() => openCard("llm-settings")}
            onOpenVitals={() => openCard("vitals")}
            syncStatus={notes.syncStatus}
          />
        </Settle>
      )}
      {/* JHealth carries its own top bar: its title is the day shown, beside the
          previous/next day control. */}
      {card === "food" && (
        <Settle className="settle-layer">
          <FoodScreen
            cameraCue={foodCue}
            onClose={climbFromCard}
            onOpenVitals={() => openCard("vitals")}
            syncStatus={notes.syncStatus}
          />
        </Settle>
      )}
      {card === "radio" && (
        <Settle className="settle-layer">
          <RadioScreen onClose={climbFromCard} />
        </Settle>
      )}

      {/* Tasks is a self-contained full-screen overlay (its own back bar), like
          Automations — so it renders outside the shared subscreen TopBar wrapper. */}
      {card === "tasks" && (
        <Settle className="settle-layer">
          <TasksScreen
            openTaskId={taskToOpen}
            onOpenTaskDone={clearTaskToOpen}
            onClose={climbFromCard}
            onOpenSession={(sessionId, agent) => {
              // Drop both the Tasks card AND the launcher beneath it, so home/Full
              // Brain is revealed (not the launcher) to receive the session handoff.
              // Leave a return marker so the back gesture climbs back to Tasks.
              dropToHome();
              setSessionBackTo("tasks");
              setOpenSession({ id: sessionId, agent });
            }}
          />
        </Settle>
      )}

      {/* The widget library brings its own full-screen page and back bar. */}
      {card === "widgets" && (
        <Settle className="settle-layer">
          <WidgetLibraryPage onClose={climbFromCard} />
        </Settle>
      )}

      {card === "coder" && (
        <Settle className="settle-layer">
          <CoderScreen
            onClose={climbFromCard}
            onOpenVitals={() => openCard("vitals")}
            syncStatus={notes.syncStatus}
          />
        </Settle>
      )}
      {card === "jlaunch" && (
        <Settle className="settle-layer">
          <JlaunchScreen onClose={climbFromCard} />
        </Settle>
      )}
      {card === "petcontrol" && (
        <Settle className="settle-layer">
          <ControlScreen onClose={climbFromCard} />
        </Settle>
      )}
      {/* One surface, two doors: the jpanel tile opens it on Messages, the Endpoints tile
          opens the same screen on its Flash tab. The flasher is no longer a screen of its
          own — it is jpanel's second tab (docs/plans/JPANEL_PLAN.md). */}
      {(card === "jpanel" || card === "endpoints") && (
        <Settle className="settle-layer">
          <JpanelScreen
            initialTab={card === "endpoints" ? "flash" : "messages"}
            send={card === "jpanel" ? panelSend : undefined}
            onClose={climbFromCard}
            onOpenGrowbot={() => {
              setGrowbotAdd(true);
              openCard("growbot");
            }}
            onOpenSettings={(panel) => {
              const link = panelSettings(panel);
              landSettings(link);
              openCard(link.card);
            }}
          />
        </Settle>
      )}

      {/* The wiki reader brings its own subscreen + TopBar (like the entity
          page), so it renders outside the shared wrapper. It stacks above the
          wiki landing (or Search, when a wiki hit is tapped there). */}
      {wikiArticle !== null && (
        <div className={wikiClosing ? "wiki-layer-closing" : undefined}>
          <WikiScreen
            key={wikiArticle}
            articleId={wikiArticle}
            syncStatus={notes.syncStatus}
            onClose={closeWikiArticle}
            onOpenTalk={setTalkArticle}
          />
        </div>
      )}

      {talkArticle !== null && (
        <TalkScreen
          key={talkArticle}
          articleId={talkArticle}
          syncStatus={notes.syncStatus}
          onClose={() => setTalkArticle(null)}
          onOpenArticle={openArticleFromTalk}
        />
      )}

      {listView !== null && (
        <ListDetailScreen
          key={listView}
          listId={listView}
          syncStatus={notes.syncStatus}
          onClose={() => {
            setListView(null);
            setListsKey((k) => k + 1);
          }}
        />
      )}

      {/* The Research Library detail (report/video) — its own subscreen + TopBar, stacked
          above the Research list card like the wiki reader over its landing. */}
      {researchDetail !== null && (
        <ResearchDetailScreen
          key={`${researchDetail.kind}-${researchDetail.id}`}
          kind={researchDetail.kind}
          id={researchDetail.id}
          syncStatus={notes.syncStatus}
          onClose={() => setResearchDetail(null)}
        />
      )}

      {noteView !== null && (
        <div className={noteClosing ? "note-layer-closing" : undefined}>
          <NoteScreen
            key={noteView.id ?? "pending"}
            source={noteView}
            resolve={notes.fetchById}
            syncStatus={notes.syncStatus}
            onClose={closeNoteView}
            onEdit={startEditFromNoteView}
            onMove={actions.startMove}
            onDelete={(id) => {
              void actions.remove(id);
              closeNoteView();
            }}
            onAddAttachment={addAttachmentTo}
            onRemoveAttachment={removeAttachmentFrom}
            onOpenEntity={setEntityView}
            // This layer holds the note's RECORD; its conversation loads on the Entry
            // surface below, so opening it drops this layer rather than stacking.
            onOpenConversation={openNoteConversation}
          />
        </div>
      )}

      {entityView !== null && (
        <div className={entityClosing ? "entity-layer-closing" : undefined}>
          <EntityScreen
            key={entityView}
            entityId={entityView}
            syncStatus={notes.syncStatus}
            onClose={closeEntityView}
            onOpenEntity={setEntityView}
            onOpenNote={(noteId) => void openNoteFromEntity(noteId)}
          />
        </div>
      )}

      {actions.moveTarget !== null && (
        <MoveDomainSheet
          target={actions.moveTarget}
          onClose={actions.cancelMove}
          onMove={(domain, destination) => void actions.submitMove(domain, destination)}
        />
      )}

      {actions.editing !== null && (
        <EditLayer
          editing={actions.editing}
          onCancel={actions.cancelEdit}
          onSave={(body) => void saveEdit(body)}
          onAddFile={(file) => addAttachmentTo(actions.editing?.id ?? "", file)}
          onRemoveAttachment={removeAttachmentFrom}
        />
      )}

      {isOwner ? <CastFloat /> : null}
      {isOwner ? (
        <WatchFloat
          onOpenChat={(sessionId, agent) => {
            dropToHome();
            setOpenSession({ id: sessionId, agent });
          }}
        />
      ) : null}
    </div>
  );
}

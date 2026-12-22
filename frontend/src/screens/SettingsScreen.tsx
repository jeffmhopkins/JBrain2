import { type ReactNode, useEffect, useRef, useState } from "react";
import { type ReadAloudPatch, emitReadAloudSettings } from "../agent/readAloudBus";
import { RETENTION_DAYS, type RetentionAction } from "../agent/types";
import type {
  AppSettings,
  BrainTtsHealth,
  BraveSettings,
  BraveTestResult,
  DebugToken,
  FeedConfig,
  GmailSettings,
  GmailTestResult,
  ImageAnalysisMode,
  TavilySettings,
  TavilyTestResult,
} from "../api/client";
import { ApiError, api } from "../api/client";
import { BUILD_SHA, BUILD_TIME } from "../buildInfo";
import { JControlCard } from "../components/JControlCard";
import { PageLayer } from "../components/PageLayer";
import { SdrRadiosCard } from "../components/SdrRadiosCard";
import {
  BotIcon,
  GlobeIcon,
  ImageIcon,
  LinkIcon,
  LockIcon,
  MicIcon,
  RadioIcon,
  RefreshIcon,
  SlidersIcon,
  SmartphoneIcon,
} from "../components/icons";
import { FONT_SCALES, type FontScale, getFontScale, setFontScale } from "../fontScale";
import { isLocationCaptureEnabled, setLocationCaptureEnabled } from "../location";
import { publicOrigin } from "../publicOrigin";
import { type ThemePref, getThemePref, setThemePref } from "../theme";
import { voiceLabel } from "../voices";
import { DevicesSettings } from "./DevicesSettings";
import { ReadTextScreen } from "./ReadTextScreen";

// The settings grew past one scroll, so the screen opens on a launcher-style tile grid
// (DESIGN.md "Navigation: the card launcher") and each category pushes its own page.
type SettingsCategory =
  | "appearance"
  | "voice"
  | "capture"
  | "radio"
  | "assistant"
  | "web"
  | "connections"
  | "access"
  | "devices"
  | "updates";

const SETTINGS_CATEGORIES: { id: SettingsCategory; title: string; icon: ReactNode }[] = [
  { id: "appearance", title: "Appearance", icon: <SlidersIcon size={24} /> },
  { id: "voice", title: "Voice", icon: <MicIcon size={24} /> },
  { id: "capture", title: "Capture", icon: <ImageIcon size={24} /> },
  { id: "radio", title: "Radio", icon: <RadioIcon size={24} /> },
  { id: "assistant", title: "Assistant", icon: <BotIcon size={24} /> },
  { id: "web", title: "Web", icon: <GlobeIcon size={24} /> },
  { id: "connections", title: "Connections", icon: <LinkIcon size={24} /> },
  { id: "access", title: "Access", icon: <LockIcon size={24} /> },
  { id: "devices", title: "Devices", icon: <SmartphoneIcon size={24} /> },
  { id: "updates", title: "Updates", icon: <RefreshIcon size={24} /> },
];

const CATEGORY_TITLE = Object.fromEntries(
  SETTINGS_CATEGORIES.map((c) => [c.id, c.title]),
) as Record<SettingsCategory, string>;

type UpdateFlags = Pick<
  AppSettings,
  "base_image_refresh" | "local_llm_auto_update" | "local_llm_patch_restore_checkpoint"
>;

const UPDATE_OPTIONS: { key: keyof UpdateFlags; title: string; meta: string }[] = [
  {
    key: "base_image_refresh",
    title: "Weekly security refresh",
    meta:
      "about once a week, rebuild the box's images on freshly downloaded base images, so " +
      "operating-system security fixes actually reach it. that update takes longer; if the " +
      "download fails it keeps the current images and tries again a day later. on by default.",
  },
  {
    key: "local_llm_auto_update",
    title: "Track newest llama.cpp",
    meta:
      "rebuild the local model engine on the newest llama.cpp, so a just-released model loads, " +
      "then test it by loading a model — and roll back to the known-good build if that fails. " +
      "an update that changed the engine pays for that test load. on by default.",
  },
  {
    key: "local_llm_patch_restore_checkpoint",
    title: "Fast Qwen loads",
    meta:
      "rebuild the local engine with the patched llama-server, which restores saved Qwen " +
      "conversations in seconds instead of minutes. compiles llama.cpp, so the next update " +
      "can take up to half an hour longer — and if that build or its test fails, the update " +
      "turns this back off and keeps the stock engine. off by default.",
  },
];

const THEME_OPTIONS: { value: ThemePref; label: string }[] = [
  { value: "system", label: "System" },
  { value: "dark", label: "Dark" },
  { value: "dark-bright", label: "Dark+" },
  { value: "light", label: "Light" },
];

const IMAGE_ANALYSIS_OPTIONS: { value: ImageAnalysisMode; label: string }[] = [
  { value: "ocr", label: "ocr only" },
  { value: "full", label: "full analysis" },
];

// A short, content-free phrase the "play sample" button renders so the owner can hear a
// voice/speaker before choosing it — never real answer text.
const VOICE_SAMPLE_TEXT = "This is how the assistant will sound when it reads your answers aloud.";

// Read-aloud models surfaced as one Kokoro | Native control: "kokoro" renders on the box (the
// on-box engine), "native" is the device's own voice.
type ReadAloudModel = "kokoro" | "native";
const MODEL_LABEL: Record<ReadAloudModel, string> = {
  kokoro: "Kokoro",
  native: "Native",
};

interface SettingsScreenProps {
  deviceLabel: string;
  onLogout: () => void;
}

export function SettingsScreen({ deviceLabel, onLogout }: SettingsScreenProps) {
  const [category, setCategory] = useState<SettingsCategory | null>(null);
  const [theme, setTheme] = useState<ThemePref>(getThemePref);
  const [fontScale, setScale] = useState<FontScale>(getFontScale);
  const [locationOn, setLocationOn] = useState<boolean>(isLocationCaptureEnabled);
  // Inline confirm per DESIGN.md — no window.confirm for destructive acts.
  const [confirmingLogout, setConfirmingLogout] = useState(false);
  // Image analysis is the FIRST server-synced setting (GET/PUT /api/settings
  // over app.settings): the worker reads it, so it must follow the account.
  // Theme and text size deliberately stay device-local for now.
  const [imageMode, setImageMode] = useState<ImageAnalysisMode | null>(null);
  // Stream real prompt/answer text to the on-box wall display (:8800). Off by default;
  // null until the server answers so the toggle doesn't flash the wrong state.
  const [brainStream, setBrainStream] = useState<boolean | null>(null);
  const [growbotPriority, setGrowbotPriority] = useState<boolean | null>(null);
  const [browseLoop, setBrowseLoop] = useState<"fast" | "b1" | null>(null);
  const [plansAutoApprove, setPlansAutoApprove] = useState<boolean | null>(null);
  // New chats' retention; undefined until loaded (null days is forever).
  const [keepNew, setKeepNew] = useState<
    { days: number | null; action: RetentionAction } | undefined
  >(undefined);
  // Read the streamed wall-display turns aloud (on-box TTS). Off by default;
  // null until the server answers. Companion to the stream toggle above.
  const [brainReadAloud, setBrainReadAloud] = useState<boolean | null>(null);
  // The voice id the read-aloud speaks answers in, plus the box's installed voices
  // (null until fetched; [] when the display is unreachable / has no models) and the
  // "play sample" state. The sample audio ref lets a new sample stop the previous one.
  const [brainAnswerVoice, setBrainAnswerVoice] = useState<string | null>(null);
  // Which engine the read-aloud renders with: "piper" (the opaque on-box marker — Kokoro on the
  // box, native fallback) or "native" (the device's own voice). null until the server answers.
  const [brainEngine, setBrainEngine] = useState<"piper" | "native" | null>(null);
  // Which engine transcribes speech (null until the settings GET lands).
  const [sttEngine, setSttEngine] = useState<"parakeet" | "whisper" | null>(null);
  // Read-aloud voice effects: speed (0.5–2.0×), pitch (semitones, ±12), and the chorus/robot
  // toggles. null until the server answers.
  const [brainSpeed, setBrainSpeed] = useState<number | null>(null);
  const [brainPitch, setBrainPitch] = useState<number | null>(null);
  const [brainChorus, setBrainChorus] = useState<boolean | null>(null);
  const [brainRobot, setBrainRobot] = useState<boolean | null>(null);
  // A transient "couldn't save that setting" notice — set when a read-aloud PUT fails (the
  // fire-and-forget save used to swallow failures, so a change silently reverted on the next load).
  const [syncError, setSyncError] = useState<string | null>(null);
  // Debounce timers for the speed/pitch sliders: onChange saves on a trailing debounce (a drag's
  // flood of values coalesces to one PUT, and a release the browser doesn't deliver still saves).
  const speedTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pitchTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [voices, setVoices] = useState<string[] | null>(null);
  const [samplePlaying, setSamplePlaying] = useState(false);
  const [sampleError, setSampleError] = useState<string | null>(null);
  const sampleAudioRef = useRef<HTMLAudioElement | null>(null);
  // The owner's read-aloud respelling map {word: "say it like"} and its inline editor. null
  // until the server answers so the panel shows nothing rather than a flash of "empty". The
  // engine health drives the voice-engine chip. `pronPlayingKey` tags which row is auditioning
  // (a lexicon word, or "" for the add-form preview) so only that Test button shows playing.
  const [lexicon, setLexicon] = useState<Record<string, string> | null>(null);
  const [ttsHealth, setTtsHealth] = useState<BrainTtsHealth | null>(null);
  const [pronAdding, setPronAdding] = useState(false);
  const [pronWord, setPronWord] = useState("");
  const [pronSay, setPronSay] = useState("");
  const [pronPlayingKey, setPronPlayingKey] = useState<string | null>(null);
  // The "read custom text" overlay: paste arbitrary prose, play it in the chosen on-box voice
  // or export it to a WAV file. On-box engine only (it renders on the box), so it opens from the
  // voice picker below.
  const [readTextOpen, setReadTextOpen] = useState(false);
  // The owner's display timezone — synced from this device's zone on app load
  // (App.tsx); shown read-only so the owner knows which zone their times render
  // in. Falls back to the browser's detected zone before the server answers.
  const browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  const [timezone, setTimezone] = useState<string>(browserZone);
  // The owner's amateur callsign. Held as typed so a half-entered "KE8X" is a legal
  // intermediate state; normalized and validated on save.
  const [callsign, setCallsign] = useState<string>("");
  const [callsignSaved, setCallsignSaved] = useState<string>("");
  // What Ops → Update does beyond deploying main. These lived in the box's `.env`, which the
  // owner has no terminal to reach (CLAUDE.md #10). null until the server answers.
  const [updateFlags, setUpdateFlags] = useState<UpdateFlags | null>(null);
  const [updatesError, setUpdatesError] = useState<string | null>(null);
  const [callsignError, setCallsignError] = useState<string | null>(null);
  const [callsignSaving, setCallsignSaving] = useState(false);

  async function saveCallsign(): Promise<void> {
    setCallsignSaving(true);
    setCallsignError(null);
    try {
      const next = await api.updateSettings({ owner_callsign: callsign.trim() });
      setCallsign(next.owner_callsign ?? "");
      setCallsignSaved(next.owner_callsign ?? "");
    } catch (err) {
      // The server refuses a mangled callsign rather than cleaning it, so its reason is
      // the useful one: a silently-stripped character would filter for a station that
      // does not exist, and an empty heard log reads as a deaf radio.
      setCallsignError(err instanceof ApiError ? err.message : "That callsign wasn't accepted.");
    } finally {
      setCallsignSaving(false);
    }
  }
  useEffect(() => {
    let stale = false;
    api
      .getSettings()
      .then((s) => {
        if (stale) return;
        setImageMode(s.image_analysis_mode);
        // An older server omits it; its only engine was whisper.
        setSttEngine(s.stt_engine ?? "whisper");
        setBrainStream(s.brain_llm_stream);
        // On unless the server says off, so an older server that omits it shows the default.
        setGrowbotPriority(s.growbot_priority !== false);
        setBrowseLoop(s.browse_loop ?? "fast");
        setPlansAutoApprove(s.plans_auto_approve === true);
        setKeepNew({
          days: s.chat_retention_days ?? null,
          action: s.chat_retention_action ?? "archive",
        });
        applyReadAloud(s);
        setLexicon(s.pronunciation_lexicon ?? {});
        if (s.owner_timezone) setTimezone(s.owner_timezone);
        setCallsign(s.owner_callsign ?? "");
        setCallsignSaved(s.owner_callsign ?? "");
        // The backend's defaults, so an older server that omits a field shows the truth.
        setUpdateFlags({
          base_image_refresh: s.base_image_refresh !== false,
          local_llm_auto_update: s.local_llm_auto_update !== false,
          local_llm_patch_restore_checkpoint: s.local_llm_patch_restore_checkpoint === true,
        });
      })
      .catch(() => {
        // Unreachable backend: show defaults so the controls are still interactive (leaving the
        // read-aloud state null would keep every read-aloud control disabled); a tap still saves.
        if (!stale) {
          setImageMode("full");
          setBrainStream(false);
          setGrowbotPriority(true);
          setBrowseLoop("fast");
          setPlansAutoApprove(false);
          setKeepNew({ days: null, action: "archive" });
          setBrainReadAloud(false);
          setBrainAnswerVoice("kokoro-af_heart");
          setBrainEngine("piper");
          setBrainSpeed(1);
          setBrainPitch(0);
          setBrainChorus(false);
          setBrainRobot(false);
          setLexicon({});
          setUpdateFlags({
            base_image_refresh: true,
            local_llm_auto_update: true,
            local_llm_patch_restore_checkpoint: false,
          });
        }
      });
    // The read-aloud engine's health drives the voice-engine chip. Its own defensive parse
    // resolves to the all-off shape on a 503/bad body, so this never rejects.
    api.brainTtsHealth().then((h) => {
      if (!stale) setTtsHealth(h);
    });
    return () => {
      stale = true;
    };
  }, []);

  // Which voices the box has installed, for the read-aloud voice picker. [] when the display
  // is unreachable / has no models.
  useEffect(() => {
    let stale = false;
    api
      .brainVoices()
      .then((v) => {
        if (!stale) setVoices(v);
      })
      .catch(() => {
        if (!stale) setVoices([]);
      });
    return () => {
      stale = true;
    };
  }, []);

  // Stop any sample still playing when the screen unmounts, and drop any pending slider-save
  // debounce (its optimistic value was already applied; a release/blur flushed a real change).
  useEffect(
    () => () => {
      sampleAudioRef.current?.pause();
      sampleAudioRef.current = null;
      if (speedTimer.current) clearTimeout(speedTimer.current);
      if (pitchTimer.current) clearTimeout(pitchTimer.current);
    },
    [],
  );

  // The archivist's Gmail connection. Status is booleans only (secrets never leave
  // the server); the three inputs are write-only — empty fields are left unchanged.
  const [gmail, setGmail] = useState<GmailSettings | null>(null);
  const [gmailId, setGmailId] = useState("");
  const [gmailSecret, setGmailSecret] = useState("");
  const [gmailToken, setGmailToken] = useState("");
  const [gmailSaving, setGmailSaving] = useState(false);
  const [gmailTest, setGmailTest] = useState<GmailTestResult | null>(null);
  const [gmailNotice, setGmailNotice] = useState<string | null>(null);
  useEffect(() => {
    let stale = false;
    api
      .getGmailSettings()
      .then((s) => {
        if (!stale) setGmail(s);
      })
      .catch(() => {});
    // The in-app Connect flow bounces back to /settings?gmail=connected|error; show
    // the outcome, refresh status, then strip the query so a reload doesn't repeat it.
    const outcome = new URLSearchParams(window.location.search).get("gmail");
    if (outcome) {
      setGmailNotice(
        outcome === "connected" ? "Gmail connected." : "Couldn't connect to Gmail — try again.",
      );
      window.history.replaceState(null, "", window.location.pathname);
    }
    return () => {
      stale = true;
    };
  }, []);

  // A full-page navigation (not fetch): OAuth consent needs a top-level redirect.
  function connectGmail() {
    window.location.href = "/api/settings/gmail/connect";
  }

  function saveGmail() {
    const patch: { client_id?: string; client_secret?: string; refresh_token?: string } = {};
    if (gmailId.trim()) patch.client_id = gmailId.trim();
    if (gmailSecret.trim()) patch.client_secret = gmailSecret.trim();
    if (gmailToken.trim()) patch.refresh_token = gmailToken.trim();
    setGmailSaving(true);
    setGmailTest(null);
    void api
      .updateGmailSettings(patch)
      .then((s) => {
        setGmail(s);
        setGmailId("");
        setGmailSecret("");
        setGmailToken("");
      })
      .finally(() => setGmailSaving(false));
  }

  function testGmail() {
    setGmailTest(null);
    void api.testGmailSettings().then(setGmailTest);
  }

  // The hosted Tavily Extract recovery tier. Status is booleans only (the key is stored
  // server-side and never returned); the panel toggles it, pastes/clears the key, and runs
  // a live "Test key" probe. See docs/plans/TAVILY_FETCH_TIER_PLAN.md.
  const [tavily, setTavily] = useState<TavilySettings | null>(null);
  const [tavilyKey, setTavilyKey] = useState("");
  const [tavilyTesting, setTavilyTesting] = useState(false);
  const [tavilyTest, setTavilyTest] = useState<TavilyTestResult | null>(null);
  useEffect(() => {
    let stale = false;
    api
      .getTavilySettings()
      .then((s) => {
        if (!stale) setTavily(s);
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, []);

  function toggleTavily() {
    if (tavily === null || !tavily.wired) return;
    setTavilyTest(null);
    void api.updateTavilySettings({ enabled: !tavily.enabled }).then(setTavily);
  }

  // The primary action: save a freshly-pasted key (if any) then run the live probe, so the owner
  // confirms the key works in one tap. With no new key it just re-tests the stored one.
  function saveAndTestTavily() {
    const key = tavilyKey.trim();
    setTavilyTest(null);
    setTavilyTesting(true);
    const saved = key
      ? api.updateTavilySettings({ api_key: key }).then((s) => {
          setTavily(s);
          setTavilyKey("");
        })
      : Promise.resolve();
    void saved
      .then(() => api.testTavilySettings())
      .then(setTavilyTest)
      .finally(() => setTavilyTesting(false));
  }

  function clearTavilyKey() {
    setTavilyTest(null);
    void api.updateTavilySettings({ clear_key: true }).then(setTavily);
  }

  // The Brave Search tier — web_search's metered middle tier (SearXNG → Brave → Tavily). Same
  // shape as Tavily's panel plus a monthly query budget and this month's usage against it, so
  // the owner stays inside Brave's free monthly credit with no terminal. See
  // docs/plans/BROWSER_AGENT_PLAN.md B3.
  const [brave, setBrave] = useState<BraveSettings | null>(null);
  const [braveKey, setBraveKey] = useState("");
  const [braveBudget, setBraveBudget] = useState("");
  const [braveTesting, setBraveTesting] = useState(false);
  const [braveTest, setBraveTest] = useState<BraveTestResult | null>(null);
  const [braveError, setBraveError] = useState<string | null>(null);
  function braveFailed(err: unknown) {
    setBraveError(err instanceof Error ? `Couldn't save: ${err.message}` : "Couldn't save.");
  }
  function applyBrave(s: BraveSettings) {
    setBraveError(null);
    setBrave(s);
    setBraveBudget(String(s.budget));
  }
  useEffect(() => {
    let stale = false;
    api
      .getBraveSettings()
      .then((s) => {
        if (stale) return;
        setBrave(s);
        setBraveBudget(String(s.budget));
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, []);

  function toggleBrave() {
    if (brave === null || !brave.wired) return;
    setBraveTest(null);
    void api.updateBraveSettings({ enabled: !brave.enabled }).then(applyBrave).catch(braveFailed);
  }

  // Save a freshly-pasted key (if any) then spend one real query proving it, refreshing the
  // status after so the usage line counts the test. With Brave switched off the key still saves
  // and the test runs anyway — the server answers that Brave is off, without sending a query.
  function saveAndTestBrave() {
    const key = braveKey.trim();
    setBraveTest(null);
    setBraveTesting(true);
    const saved = key
      ? api.updateBraveSettings({ api_key: key }).then((s) => {
          applyBrave(s);
          setBraveKey("");
        })
      : Promise.resolve();
    void saved
      .then(() => api.testBraveSettings())
      .then(setBraveTest)
      .then(() => api.getBraveSettings())
      .then(applyBrave)
      .catch(braveFailed)
      .finally(() => setBraveTesting(false));
  }

  function clearBraveKey() {
    setBraveTest(null);
    void api.updateBraveSettings({ api_key: "" }).then(applyBrave).catch(braveFailed);
  }

  // The budget saves on blur/Enter; anything but a whole number in range snaps back.
  function commitBraveBudget() {
    if (brave === null) return;
    const n = Number(braveBudget);
    if (!Number.isInteger(n) || n < 1 || n > 100000) {
      setBraveBudget(String(brave.budget));
      return;
    }
    if (n === brave.budget) return;
    void api
      .updateBraveSettings({ monthly_budget: n })
      .then(applyBrave)
      .catch((err: unknown) => {
        setBraveBudget(String(brave.budget));
        braveFailed(err);
      });
  }

  // The read-only appointments ICS feed — a revocable subscribe URL the owner
  // hands to a calendar app. Server-held token; absent => the feed is off.
  const [feed, setFeed] = useState<FeedConfig | null>(null);
  const [copied, setCopied] = useState(false);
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

  const feedUrl =
    feed?.token != null ? `${publicOrigin()}/api/feed/appointments.ics?token=${feed.token}` : "";

  function generateFeed() {
    setCopied(false);
    void api
      .rotateFeed()
      .then(setFeed)
      .catch(() => {});
  }

  function disableFeed() {
    setCopied(false);
    void api
      .disableFeed()
      .then(() => setFeed({ enabled: false, token: null }))
      .catch(() => {});
  }

  function copyFeed() {
    if (feedUrl) {
      void navigator.clipboard?.writeText(feedUrl);
      setCopied(true);
    }
  }

  // Debug access (Claude): owner-minted, revocable, time-boxed capability tokens.
  // The minted payload (server URL + key) is shown ONCE, here, to copy and hand off.
  const [debugTokens, setDebugTokens] = useState<DebugToken[] | null>(null);
  const [debugLabel, setDebugLabel] = useState("");
  const [debugTtl, setDebugTtl] = useState<number>(24);
  const [mintedPayload, setMintedPayload] = useState<string | null>(null);
  const [payloadCopied, setPayloadCopied] = useState(false);
  const [debugError, setDebugError] = useState<string | null>(null);
  const [revoking, setRevoking] = useState<string | null>(null);

  function loadDebugTokens() {
    void api
      .debugTokens()
      .then(setDebugTokens)
      .catch(() => setDebugTokens([]));
  }
  useEffect(loadDebugTokens, []);

  function mintDebugToken() {
    setDebugError(null);
    setPayloadCopied(false);
    void api
      .mintDebugToken(debugLabel.trim() || "Claude debug", debugTtl)
      .then((m) => {
        setMintedPayload(m.payload);
        setDebugLabel("");
        loadDebugTokens();
      })
      .catch((e) => {
        setDebugError(
          e instanceof ApiError && e.status === 409
            ? "Debug access is off on the server (set JBRAIN_DEBUG_ACCESS_ENABLED)."
            : "Could not mint a token.",
        );
      });
  }

  function revokeDebugToken(id: string) {
    void api
      .revokeDebugToken(id)
      .then(loadDebugTokens)
      .catch(() => {});
    setRevoking(null);
  }

  function suspendDebugToken(id: string) {
    void api
      .suspendDebugToken(id)
      .then(loadDebugTokens)
      .catch(() => {});
  }

  function resumeDebugToken(id: string) {
    void api
      .resumeDebugToken(id)
      .then(loadDebugTokens)
      .catch(() => {});
  }

  const DEBUG_TTL_OPTIONS: { hours: number; label: string }[] = [
    { hours: 1, label: "1h" },
    { hours: 24, label: "24h" },
    { hours: 24 * 7, label: "7d" },
    { hours: 24 * 30, label: "30d" },
  ];

  // Show only live tokens (active or suspended); revoked/expired ones are dropped
  // rather than kept as history.
  const liveDebugTokens = (Array.isArray(debugTokens) ? debugTokens : []).filter(
    (t) => t.revoked_at == null && !(t.expires_at != null && new Date(t.expires_at) < new Date()),
  );

  function pick(pref: ThemePref) {
    setThemePref(pref);
    setTheme(pref);
  }

  function pickSttEngine(engine: "parakeet" | "whisper") {
    setSttEngine(engine); // optimistic — the sync dot reports trouble
    void api.updateSettings({ stt_engine: engine }).catch(() => {});
  }

  function pickImageMode(mode: ImageAnalysisMode) {
    setImageMode(mode); // optimistic — the sync dot reports trouble
    void api.updateSettings({ image_analysis_mode: mode }).catch(() => {});
  }

  function pickBrowseLoop(loop: "fast" | "b1") {
    setBrowseLoop(loop); // optimistic
    void api.updateSettings({ browse_loop: loop }).catch(() => {});
  }

  function pickKeepNew(next: { days: number | null; action: RetentionAction }) {
    const before = keepNew;
    setKeepNew(next); // optimistic
    void api
      .updateSettings({ chat_retention_days: next.days, chat_retention_action: next.action })
      .catch(() => setKeepNew(before));
  }

  function pickPlansAutoApprove(on: boolean) {
    setPlansAutoApprove(on); // optimistic
    void api.updateSettings({ plans_auto_approve: on }).catch(() => setPlansAutoApprove(!on));
  }

  function pickUpdateFlag(key: keyof UpdateFlags, on: boolean) {
    if (updateFlags === null) return;
    setUpdateFlags({ ...updateFlags, [key]: on }); // optimistic
    setUpdatesError(null);
    void api.updateSettings({ [key]: on }).catch(() => {
      // Only this switch: another one flipped meanwhile may well have saved.
      setUpdateFlags((flags) => (flags === null ? flags : { ...flags, [key]: !on }));
      setUpdatesError("Couldn't save that — check the connection to the box, then try again.");
    });
  }

  function pickGrowbotPriority(on: boolean) {
    setGrowbotPriority(on); // optimistic
    void api.updateSettings({ growbot_priority: on }).catch(() => setGrowbotPriority(!on));
  }

  function pickBrainStream(on: boolean) {
    setBrainStream(on); // optimistic
    void api.updateSettings({ brain_llm_stream: on }).catch(() => {});
  }

  // Reconcile all read-aloud state from an authoritative settings object (the mount GET, or a
  // re-GET after a failed save). A function declaration so the mount effect above can call it.
  function applyReadAloud(s: AppSettings) {
    setBrainReadAloud(s.brain_read_aloud);
    setBrainAnswerVoice(s.brain_answer_voice);
    setBrainEngine(s.brain_read_aloud_engine);
    setBrainSpeed(s.brain_answer_speed);
    setBrainPitch(s.brain_answer_pitch);
    setBrainChorus(s.brain_answer_chorus);
    setBrainRobot(s.brain_answer_robot);
  }

  // Persist a read-aloud change: broadcast it to the always-mounted chat hook (HomeScreen), PUT
  // it, and — the fix for "settings often don't take" — SURFACE a failure instead of swallowing
  // it, re-fetching the server's truth so a control never keeps showing an unsaved value. The
  // caller sets optimistic state first (instant feedback); a successful PUT makes that value real.
  function commitReadAloud(patch: ReadAloudPatch) {
    setSyncError(null);
    setSampleError(null);
    emitReadAloudSettings(patch);
    void api.updateSettings(patch).catch(() => {
      setSyncError("Couldn't save that — check the connection to the box, then try again.");
      void api
        .getSettings()
        .then(applyReadAloud)
        .catch(() => {});
    });
  }

  function pickBrainReadAloud(on: boolean) {
    setBrainReadAloud(on); // optimistic
    commitReadAloud({ brain_read_aloud: on });
  }

  function pickAnswerVoice(id: string) {
    setBrainAnswerVoice(id); // optimistic
    commitReadAloud({ brain_answer_voice: id });
  }

  function pickSpeed(v: number) {
    setBrainSpeed(v); // optimistic
    commitReadAloud({ brain_answer_speed: v });
  }

  function pickPitch(v: number) {
    setBrainPitch(v); // optimistic
    commitReadAloud({ brain_answer_pitch: v });
  }

  function pickChorus(on: boolean) {
    setBrainChorus(on); // optimistic
    commitReadAloud({ brain_answer_chorus: on });
  }

  function pickRobot(on: boolean) {
    setBrainRobot(on); // optimistic
    commitReadAloud({ brain_answer_robot: on });
  }

  // A slider moved: update the label immediately, and SAVE on a trailing debounce — a drag's
  // flood of values coalesces to one PUT, and (the slider bug) a release the browser doesn't
  // deliver as pointerup/keyup still persists. A release/blur flushes the pending save at once.
  function onSpeedInput(v: number) {
    setBrainSpeed(v);
    if (speedTimer.current) clearTimeout(speedTimer.current);
    speedTimer.current = setTimeout(() => pickSpeed(v), 350);
  }
  function onPitchInput(v: number) {
    setBrainPitch(v);
    if (pitchTimer.current) clearTimeout(pitchTimer.current);
    pitchTimer.current = setTimeout(() => pickPitch(v), 350);
  }
  function commitSpeed(v: number) {
    if (speedTimer.current) {
      clearTimeout(speedTimer.current);
      speedTimer.current = null;
    }
    pickSpeed(v);
  }
  function commitPitch(v: number) {
    if (pitchTimer.current) {
      clearTimeout(pitchTimer.current);
      pitchTimer.current = null;
    }
    pickPitch(v);
  }

  // The read-aloud model is a view over two settings. "native" is the device's own voice;
  // "kokoro" renders on-box (the opaque "piper" on-box engine). All installed voices are
  // Kokoro ids ("kokoro-*") now.
  const installedVoices = voices ?? [];
  const kokoroVoices = installedVoices.filter((v) => v.startsWith("kokoro-"));
  const currentModel: ReadAloudModel | null =
    brainEngine === null ? null : brainEngine === "native" ? "native" : "kokoro";
  // Kokoro is always offered — the box serves Kokoro on the on-box engine.
  const models: ReadAloudModel[] = ["kokoro", "native"];

  // Switch model: "native" flips the engine; "kokoro" ensures the on-box engine (still the
  // opaque "piper" literal) and steers the answer voice to a Kokoro id when it isn't already one.
  function pickModel(model: ReadAloudModel) {
    if (model === "native") {
      setBrainEngine("native"); // optimistic
      commitReadAloud({ brain_read_aloud_engine: "native" });
      return;
    }
    // Kokoro: flip the engine AND steer the voice to a Kokoro id in ONE PUT, so the two can't
    // half-fail (they were two independent saves before).
    const patch: ReadAloudPatch = {};
    if (brainEngine !== "piper") {
      setBrainEngine("piper");
      patch.brain_read_aloud_engine = "piper";
    }
    if (!(brainAnswerVoice ?? "").startsWith("kokoro-") && kokoroVoices[0]) {
      setBrainAnswerVoice(kokoroVoices[0]);
      patch.brain_answer_voice = kokoroVoices[0];
    }
    if (Object.keys(patch).length) commitReadAloud(patch);
  }

  // The owner's current voice effects, applied to every on-box preview (Play sample / pronunciation
  // audition / Read-custom-text) so a preview sounds like the real read-aloud will.
  const previewFx = () => ({
    pitch: brainPitch ?? 0,
    chorus: brainChorus ?? false,
    robot: brainRobot ?? false,
  });

  // Render + play a short sample of `voice` on the box, so a voice can be auditioned before
  // it's used. A new sample stops any previous one.
  function playVoiceSample(voice: string) {
    if (!voice) return;
    setSampleError(null);
    sampleAudioRef.current?.pause();
    sampleAudioRef.current = null;
    setSamplePlaying(true);
    void api
      .brainTts(voice, VOICE_SAMPLE_TEXT, undefined, brainSpeed ?? 1, undefined, previewFx())
      .then((blob) => {
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        sampleAudioRef.current = audio;
        const done = () => {
          URL.revokeObjectURL(url);
          setSamplePlaying(false);
          if (sampleAudioRef.current === audio) sampleAudioRef.current = null;
        };
        audio.onended = done;
        audio.onerror = () => {
          done();
          setSampleError("Couldn't play a sample — is the box reachable?");
        };
        void audio.play().catch(() => {
          done();
          setSampleError("Couldn't play a sample.");
        });
      })
      .catch(() => {
        setSamplePlaying(false);
        setSampleError("Couldn't reach the box to render a sample.");
      });
  }

  function playSample() {
    if (brainAnswerVoice) playVoiceSample(brainAnswerVoice);
  }

  // Render + play arbitrary `text` in the chosen on-box voice, so the owner can hear how a
  // respelling will sound before saving it. Modeled on playVoiceSample; `key` tags which row is
  // auditioning (a lexicon word, or "" for the add-form preview) so only that Test button shows
  // playing. Reuses the shared sample-audio slot so a new play stops the previous one.
  function playText(text: string, key: string) {
    const value = text.trim();
    if (!value) return;
    const voice = brainAnswerVoice ?? kokoroVoices[0] ?? "kokoro-af_heart";
    setSampleError(null);
    sampleAudioRef.current?.pause();
    sampleAudioRef.current = null;
    setPronPlayingKey(key);
    void api
      .brainTts(voice, value, undefined, brainSpeed ?? 1, undefined, previewFx())
      .then((blob) => {
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        sampleAudioRef.current = audio;
        const done = () => {
          URL.revokeObjectURL(url);
          setPronPlayingKey((k) => (k === key ? null : k));
          if (sampleAudioRef.current === audio) sampleAudioRef.current = null;
        };
        audio.onended = done;
        audio.onerror = () => {
          done();
          setSampleError("Couldn't play a sample — is the box reachable?");
        };
        void audio.play().catch(() => {
          done();
          setSampleError("Couldn't play a sample.");
        });
      })
      .catch(() => {
        setPronPlayingKey(null);
        setSampleError("Couldn't reach the box to render a sample.");
      });
  }

  // The respelling map is stored whole — PUT /api/settings REPLACES pronunciation_lexicon — so
  // every mutation sends the FULL map. Optimistic: the local map updates before the write lands.
  function saveLexicon(next: Record<string, string>) {
    setLexicon(next);
    emitReadAloudSettings({ pronunciation_lexicon: next });
    void api.updateSettings({ pronunciation_lexicon: next }).catch(() => {});
  }

  function addPronunciation() {
    const word = pronWord.trim();
    const say = pronSay.trim();
    if (!word || !say) return;
    saveLexicon({ ...(lexicon ?? {}), [word]: say });
    setPronWord("");
    setPronSay("");
    setPronAdding(false);
  }

  function removePronunciation(word: string) {
    const next = { ...(lexicon ?? {}) };
    delete next[word];
    saveLexicon(next);
  }

  return (
    <main className="screen-body settings">
      <div className="tile-grid settings-grid">
        {SETTINGS_CATEGORIES.map((c) => (
          <div key={c.id} className="tile-slot">
            <button type="button" className="tile" onClick={() => setCategory(c.id)}>
              <span className="tile-icon">{c.icon}</span>
              <span className="tile-title">{c.title}</span>
            </button>
          </div>
        ))}
      </div>

      {category !== null && (
        <PageLayer
          title={CATEGORY_TITLE[category]}
          onBack={() => setCategory(null)}
          bodyClassName="settings"
        >
          {category === "appearance" && (
            <>
              <section className="settings-card">
                <h2 className="settings-label">Theme</h2>
                <div className="theme-picker" aria-label="Theme">
                  {THEME_OPTIONS.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      aria-pressed={theme === opt.value}
                      className={`seg${theme === opt.value ? " seg-on" : ""}`}
                      onClick={() => pick(opt.value)}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </section>

              <section className="settings-card">
                <h2 className="settings-label">Text size</h2>
                <div className="theme-picker" aria-label="Text size">
                  {FONT_SCALES.map((scale) => (
                    <button
                      key={scale}
                      type="button"
                      aria-pressed={fontScale === scale}
                      className={`seg${fontScale === scale ? " seg-on" : ""}`}
                      onClick={() => {
                        setFontScale(scale);
                        setScale(scale);
                      }}
                    >
                      {scale}%
                    </button>
                  ))}
                </div>
              </section>
            </>
          )}
          {category === "voice" && (
            <>
              <section className="settings-card">
                <h2 className="settings-label">Stream LLM to wall display</h2>
                <p className="settings-meta">
                  shows each chat turn on the on-box neural-brain display (:8800) as tendrils with
                  the prompt and answer text streaming along them, plus a fade-out popup of the
                  answer. this puts your real prompt and answer text on that display, which has no
                  login — only turn it on when the display is the box's own monitor (or bound to
                  localhost), never an exposed LAN screen. off by default.
                </p>
                <div className="theme-picker" aria-label="Stream LLM to wall display">
                  {[true, false].map((on) => (
                    <button
                      key={on ? "on" : "off"}
                      type="button"
                      aria-pressed={brainStream === on}
                      className={`seg${brainStream === on ? " seg-on" : ""}`}
                      disabled={brainStream === null}
                      onClick={() => pickBrainStream(on)}
                    >
                      {on ? "On" : "Off"}
                    </button>
                  ))}
                </div>
              </section>

              <section className="settings-card">
                <h2 className="settings-label">Read wall display aloud</h2>
                <p className="settings-meta">
                  speaks each streamed chat turn out loud on the box, rendered by Kokoro. companion
                  to the stream toggle above — it reads the same prompt and answer text, so it only
                  speaks when streaming is on and the display is the box's own monitor. the display
                  shows its voice panel only while this is on and voices are installed. off by
                  default.
                </p>
                <div className="theme-picker" aria-label="Read wall display aloud">
                  {[true, false].map((on) => (
                    <button
                      key={on ? "on" : "off"}
                      type="button"
                      aria-pressed={brainReadAloud === on}
                      className={`seg${brainReadAloud === on ? " seg-on" : ""}`}
                      disabled={brainReadAloud === null}
                      onClick={() => pickBrainReadAloud(on)}
                    >
                      {on ? "On" : "Off"}
                    </button>
                  ))}
                </div>
              </section>

              <section className="settings-card">
                <h2 className="settings-label">Read-aloud voice</h2>
                <p className="settings-meta">
                  how the assistant reads answers aloud in chat (and on the wall display). pick a
                  model: <b>Kokoro</b> renders natural voices on the box; <b>Native</b> uses this
                  device's built-in voice. Kokoro falls back to native when the box can't be
                  reached.
                </p>
                <div className="theme-picker" aria-label="Read-aloud model">
                  {models.map((model) => (
                    <button
                      key={model}
                      type="button"
                      aria-pressed={currentModel === model}
                      className={`seg${currentModel === model ? " seg-on" : ""}`}
                      disabled={brainEngine === null}
                      onClick={() => pickModel(model)}
                    >
                      {MODEL_LABEL[model]}
                    </button>
                  ))}
                </div>
                {brainEngine !== "native" &&
                  (voices === null ? (
                    <div className="settings-value">…</div>
                  ) : voices.length === 0 ? (
                    <p className="settings-meta">
                      no voices installed on the box, or the display is unreachable — install them
                      with deploy/tts-stt/install-tts.sh. read-aloud uses this device's built-in
                      voice until then.
                    </p>
                  ) : (
                    <>
                      <p className="settings-meta">
                        Kokoro's natural English voices — American and British. play a sample to
                        hear one before choosing it.
                      </p>
                      <label className="settings-field">
                        Kokoro voice
                        <select
                          aria-label="Kokoro voice"
                          value={brainAnswerVoice ?? ""}
                          onChange={(e) => pickAnswerVoice(e.target.value)}
                        >
                          {/* Surface the saved Kokoro voice when the box doesn't list it so it isn't blank. */}
                          {brainAnswerVoice && !voices.includes(brainAnswerVoice) && (
                            <option value={brainAnswerVoice}>{voiceLabel(brainAnswerVoice)}</option>
                          )}
                          {kokoroVoices.map((v) => (
                            <option key={v} value={v}>
                              {voiceLabel(v)}
                            </option>
                          ))}
                        </select>
                      </label>
                      <div className="settings-actions">
                        <button
                          type="button"
                          className="seg"
                          disabled={!brainAnswerVoice || samplePlaying}
                          onClick={playSample}
                        >
                          {samplePlaying ? "Playing…" : "Play sample"}
                        </button>
                        <button
                          type="button"
                          className="seg"
                          disabled={!brainAnswerVoice}
                          onClick={() => setReadTextOpen(true)}
                        >
                          Read custom text
                        </button>
                      </div>
                      {sampleError && <p className="settings-meta settings-error">{sampleError}</p>}
                    </>
                  ))}

                {/* Voice effects. Speed + pitch apply to BOTH engines (native maps them onto the browser
                  utterance); chorus + robot are on-box (Kokoro) ffmpeg effects, so they're offered only
                  on the Kokoro model. Sliders save on a trailing debounce (drag updates the label live);
                  a release/blur flushes the save at once. */}
                <div className="settings-fx">
                  <p className="settings-meta">
                    Voice effects — applied to chat read-aloud and the wall display.
                  </p>
                  {syncError && <p className="settings-meta settings-error">{syncError}</p>}
                  <label className="settings-field">
                    Reading speed: {(brainSpeed ?? 1).toFixed(2)}×
                    <input
                      type="range"
                      min={0.5}
                      max={2}
                      step={0.05}
                      value={brainSpeed ?? 1}
                      aria-label="Reading speed"
                      disabled={brainSpeed === null}
                      onChange={(e) => onSpeedInput(Number(e.target.value))}
                      onPointerUp={(e) => commitSpeed(Number(e.currentTarget.value))}
                      onKeyUp={(e) => commitSpeed(Number(e.currentTarget.value))}
                      onBlur={(e) => commitSpeed(Number(e.currentTarget.value))}
                    />
                  </label>
                  <label className="settings-field">
                    Pitch: {(brainPitch ?? 0) > 0 ? "+" : ""}
                    {(brainPitch ?? 0).toFixed(2)} semitones
                    {/* Quarter-semitone steps: a whole semitone was too coarse to tune a voice by ear. */}
                    <input
                      type="range"
                      min={-12}
                      max={12}
                      step={0.25}
                      value={brainPitch ?? 0}
                      aria-label="Pitch"
                      disabled={brainPitch === null}
                      onChange={(e) => onPitchInput(Number(e.target.value))}
                      onPointerUp={(e) => commitPitch(Number(e.currentTarget.value))}
                      onKeyUp={(e) => commitPitch(Number(e.currentTarget.value))}
                      onBlur={(e) => commitPitch(Number(e.currentTarget.value))}
                    />
                  </label>
                  {currentModel === "kokoro" && (
                    <div className="theme-picker" aria-label="Voice character effects">
                      <button
                        type="button"
                        aria-pressed={brainChorus === true}
                        className={`seg${brainChorus ? " seg-on" : ""}`}
                        disabled={brainChorus === null}
                        onClick={() => pickChorus(!brainChorus)}
                      >
                        Chorus
                      </button>
                      <button
                        type="button"
                        aria-pressed={brainRobot === true}
                        className={`seg${brainRobot ? " seg-on" : ""}`}
                        disabled={brainRobot === null}
                        onClick={() => pickRobot(!brainRobot)}
                      >
                        Robot
                      </button>
                    </div>
                  )}
                </div>

                {/* Pronunciations — the owner's respelling map, on-box (Kokoro) only, gated the same
                  way as the voice picker. The whole map is PUT on every edit (REPLACE semantics). */}
                {currentModel === "kokoro" && (
                  <div className="pron">
                    {ttsHealth && ttsHealth.g2p !== "unavailable" && (
                      <div
                        className={`pron-chip ${ttsHealth.g2p === "misaki" ? "pron-chip-ok" : "pron-chip-warn"}`}
                      >
                        <span className="pron-dot" />
                        {ttsHealth.g2p === "misaki"
                          ? "Voice engine: misaki ✓"
                          : "Voice engine: espeak — pronunciations still apply, quality limited"}
                      </div>
                    )}
                    <div className="pron-card">
                      <div className="pron-card-h">
                        <div className="pron-card-t">How to say a word</div>
                        <div className="pron-card-d">
                          Type a word and how it should sound. Read-aloud says it your way — no
                          phonetics needed. Applies everywhere the box reads text.
                        </div>
                      </div>
                      <div className="pron-rows" aria-label="Pronunciations">
                        {lexicon === null ? null : Object.keys(lexicon).length === 0 ? (
                          <div className="pron-empty">
                            No custom pronunciations yet. Add one below.
                          </div>
                        ) : (
                          Object.entries(lexicon).map(([word, say]) => (
                            <div className="pron-row" key={word}>
                              <span className="pron-word">{word}</span>
                              <span className="pron-arrow">→</span>
                              <span className="pron-say">{say}</span>
                              <button
                                type="button"
                                className={`pron-icon-btn pron-icon-play${pronPlayingKey === word ? " pron-playing" : ""}`}
                                title="Test"
                                aria-label={`Test ${word}`}
                                onClick={() => playText(say, word)}
                              >
                                {pronPlayingKey === word ? "❚❚" : "▷"}
                              </button>
                              <button
                                type="button"
                                className="pron-icon-btn"
                                title="Remove"
                                aria-label={`Remove ${word}`}
                                onClick={() => removePronunciation(word)}
                              >
                                ✕
                              </button>
                            </div>
                          ))
                        )}
                      </div>
                      {pronAdding ? (
                        <div className="pron-adder">
                          <div className="pron-two">
                            <label className="pron-field">
                              Word
                              <input
                                value={pronWord}
                                placeholder="Titusville"
                                aria-label="Word"
                                onChange={(e) => setPronWord(e.target.value)}
                              />
                            </label>
                            <label className="pron-field">
                              Say it like
                              <input
                                value={pronSay}
                                placeholder="Tight us ville"
                                aria-label="Say it like"
                                onChange={(e) => setPronSay(e.target.value)}
                              />
                            </label>
                          </div>
                          <div className="pron-actions">
                            <button
                              type="button"
                              className="pron-btn pron-btn-test"
                              disabled={!pronSay.trim()}
                              onClick={() => playText(pronSay, "")}
                            >
                              {pronPlayingKey === "" ? "❚❚ Playing" : "▷ Test"}
                            </button>
                            <button
                              type="button"
                              className="pron-btn pron-btn-ghost"
                              onClick={() => {
                                setPronAdding(false);
                                setPronWord("");
                                setPronSay("");
                              }}
                            >
                              Cancel
                            </button>
                            <button
                              type="button"
                              className="pron-btn pron-btn-primary"
                              disabled={!pronWord.trim() || !pronSay.trim()}
                              onClick={addPronunciation}
                            >
                              Save
                            </button>
                          </div>
                        </div>
                      ) : (
                        <button
                          type="button"
                          className="pron-add-row"
                          onClick={() => setPronAdding(true)}
                        >
                          ＋ Add a pronunciation
                        </button>
                      )}
                    </div>
                    <p className="pron-note">
                      Tip: spell it the way it sounds, splitting into chunks with spaces —
                      “Cholmondeley → Chumley”, “GIF → jiff”.
                    </p>
                  </div>
                )}
              </section>

              <section className="settings-card">
                <h2 className="settings-label">Speech-to-text</h2>
                <p className="settings-meta">
                  which engine on the box turns speech into words — voice notes, recordings, the
                  room panel and the radio. <b>Parakeet</b> is fast and hears everything as English;{" "}
                  <b>Whisper</b> is slower and hears other languages too. if Parakeet can't answer,
                  the box uses Whisper for that clip.
                </p>
                <div className="theme-picker" aria-label="Speech-to-text engine">
                  {(["parakeet", "whisper"] as const).map((engine) => (
                    <button
                      key={engine}
                      type="button"
                      aria-pressed={sttEngine === engine}
                      className={`seg${sttEngine === engine ? " seg-on" : ""}`}
                      disabled={sttEngine === null}
                      onClick={() => pickSttEngine(engine)}
                    >
                      {engine === "parakeet" ? "Parakeet" : "Whisper"}
                    </button>
                  ))}
                </div>
              </section>
            </>
          )}
          {category === "capture" && (
            <>
              <section className="settings-card">
                <h2 className="settings-label">Image analysis</h2>
                <p className="settings-meta">
                  how much a vision model reads from attached images — ocr only transcribes the text
                  verbatim; full analysis adds a salient description the fact pipeline mines. either
                  way, capture never waits — vision runs after sync.
                </p>
                <div className="theme-picker" aria-label="Image analysis">
                  {IMAGE_ANALYSIS_OPTIONS.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      aria-pressed={imageMode === opt.value}
                      className={`seg${imageMode === opt.value ? " seg-on" : ""}`}
                      onClick={() => pickImageMode(opt.value)}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </section>

              <section className="settings-card">
                <h2 className="settings-label">Capture location</h2>
                <p className="settings-meta">
                  tags notes with where they were written — only when a fresh fix exists; capture
                  never waits for GPS.
                </p>
                <div className="theme-picker" aria-label="Capture location">
                  {[true, false].map((on) => (
                    <button
                      key={on ? "on" : "off"}
                      type="button"
                      aria-pressed={locationOn === on}
                      className={`seg${locationOn === on ? " seg-on" : ""}`}
                      onClick={() => {
                        setLocationCaptureEnabled(on);
                        setLocationOn(on);
                      }}
                    >
                      {on ? "On" : "Off"}
                    </button>
                  ))}
                </div>
              </section>

              <section className="settings-card">
                <h2 className="settings-label">Time zone</h2>
                <p className="settings-meta">
                  appointment times and other dates render in this zone — synced automatically from
                  this device, so the assistant's answers match the cards.
                </p>
                <div className="settings-value" aria-label="Time zone">
                  {timezone}
                </div>
              </section>
            </>
          )}
          {category === "radio" && (
            <>
              <SdrRadiosCard />

              <section className="settings-card">
                <h2 className="settings-label">Amateur callsign</h2>
                <p className="settings-meta">
                  your callsign, with or without an SSID. The Radio screen uses it to tell your own
                  traffic apart from everyone else's on a packet channel that is mostly other
                  people. A bare callsign matches every SSID you use, so <code>KE8XYZ</code> covers
                  both the truck and the handheld. Leave it empty if you would rather not say.
                </p>
                <label className="settings-field">
                  Callsign
                  <input
                    value={callsign}
                    placeholder="not set"
                    spellCheck={false}
                    autoCapitalize="characters"
                    autoComplete="off"
                    onChange={(e) => {
                      setCallsign(e.target.value.toUpperCase());
                      setCallsignError(null);
                    }}
                  />
                </label>
                <div className="settings-actions">
                  <button
                    type="button"
                    className="seg"
                    // A distinct accessible name: this screen already has a Save in the Gmail
                    // card, and two controls that announce themselves identically are ambiguous
                    // to anyone not looking at which card they are in.
                    aria-label="Save callsign"
                    disabled={callsignSaving || callsign.trim() === callsignSaved}
                    onClick={() => void saveCallsign()}
                  >
                    {callsignSaving ? "Saving…" : "Save"}
                  </button>
                </div>
                {callsignError !== null && (
                  <p className="settings-meta" role="alert" style={{ color: "var(--danger)" }}>
                    {callsignError}
                  </p>
                )}
              </section>
            </>
          )}
          {category === "assistant" && (
            <section className="settings-card">
              <h2 className="settings-label">Keep new chats</h2>
              <p className="settings-meta">
                how long a new chat is kept after its last message, and what happens then. each chat
                can change its own in its Settings tab. chats you already have keep theirs. forever
                by default.
              </p>
              <div className="theme-picker" aria-label="Keep new chats">
                {RETENTION_DAYS.map((d) => (
                  <button
                    key={String(d)}
                    type="button"
                    aria-pressed={keepNew?.days === d}
                    className={`seg${keepNew?.days === d ? " seg-on" : ""}`}
                    disabled={keepNew === undefined}
                    onClick={() =>
                      keepNew &&
                      // Forever forgets a Delete, as the server does.
                      pickKeepNew({ days: d, action: d === null ? "archive" : keepNew.action })
                    }
                  >
                    {d === null ? "Forever" : d === 365 ? "1 year" : `${d} days`}
                  </button>
                ))}
              </div>
              {keepNew && keepNew.days !== null && (
                <div className="theme-picker" aria-label="When a new chat runs out">
                  {(["archive", "delete"] as const).map((a) => (
                    <button
                      key={a}
                      type="button"
                      aria-pressed={keepNew.action === a}
                      className={`seg${keepNew.action === a ? " seg-on" : ""}`}
                      onClick={() => pickKeepNew({ ...keepNew, action: a })}
                    >
                      {a === "archive" ? "Archive it" : "Delete it"}
                    </button>
                  ))}
                </div>
              )}
            </section>
          )}
          {category === "assistant" && (
            <section className="settings-card">
              <h2 className="settings-label">Auto-approve plans</h2>
              <p className="settings-meta">
                on, a plan the assistant writes is approved as it saves it and keeps going on its
                own, one task per turn, with no Approve tap. a change to the plan's tasks is
                approved the same way. the tap is what stops a web page from talking the assistant
                into new work, so leave it off unless you watch the plans it runs. off by default.
              </p>
              <div className="theme-picker" aria-label="Auto-approve plans">
                {[true, false].map((on) => (
                  <button
                    key={on ? "on" : "off"}
                    type="button"
                    aria-pressed={plansAutoApprove === on}
                    className={`seg${plansAutoApprove === on ? " seg-on" : ""}`}
                    disabled={plansAutoApprove === null}
                    onClick={() => pickPlansAutoApprove(on)}
                  >
                    {on ? "On" : "Off"}
                  </button>
                ))}
              </div>
            </section>
          )}
          {category === "web" && (
            <>
              <section className="settings-card">
                <div className="settings-cardhead">
                  <h2 className="settings-label">Tavily web search &amp; fetch</h2>
                  <span
                    className={`settings-pill${tavily?.effective ? " on" : ""}`}
                    aria-label="Tavily status"
                  >
                    <span className="dot" />
                    {tavily === null
                      ? "…"
                      : !tavily.wired
                        ? "Unavailable"
                        : tavily.effective
                          ? tavily.health === "quota"
                            ? "Out of credits"
                            : tavily.health === "key_rejected"
                              ? "Key rejected"
                              : "Active"
                          : tavily.enabled
                            ? "No key"
                            : "Off"}
                  </span>
                </div>
                <p className="settings-meta">
                  the last web-search fallback (after the box's own engines and Brave), and a hosted
                  reader for pages the box can't — bot walls, paywalls, JavaScript-only sites. Paste
                  your Tavily API key and Save &amp; test. The key is stored on the server and never
                  shown again.
                </p>
                {tavily?.effective && tavily.health !== "ok" && (
                  <p className="settings-meta settings-error" aria-label="Tavily health">
                    {tavily.health_detail || "Tavily is failing"}
                    {tavily.health_since &&
                      ` since ${new Date(tavily.health_since).toLocaleString()}`}
                    .{" "}
                    {tavily.health === "rate_limited"
                      ? "It should clear within a minute."
                      : "Web search is using the box's own engines until this clears."}
                  </p>
                )}
                <div className="settings-switch-row">
                  <span className="settings-meta" style={{ margin: 0 }}>
                    Enable the tier
                  </span>
                  <button
                    type="button"
                    role="switch"
                    aria-label="Enable Tavily"
                    aria-checked={tavily?.enabled ?? false}
                    className={`settings-switch${tavily?.enabled ? " on" : ""}`}
                    disabled={tavily === null || !tavily.wired}
                    onClick={toggleTavily}
                  >
                    <span className="knob" />
                  </button>
                </div>
                <label className="settings-field">
                  API key
                  <input
                    type="password"
                    autoComplete="off"
                    placeholder={tavily?.key_set ? "•••••• (saved)" : "tvly-…"}
                    value={tavilyKey}
                    onChange={(e) => setTavilyKey(e.target.value)}
                  />
                </label>
                <div className="settings-actions">
                  <button
                    type="button"
                    className="seg"
                    disabled={
                      tavilyTesting || !tavily?.enabled || (!tavilyKey.trim() && !tavily?.key_set)
                    }
                    onClick={saveAndTestTavily}
                  >
                    {tavilyTesting ? "Testing…" : "Save & test"}
                  </button>
                  <button
                    type="button"
                    className="seg"
                    disabled={!tavily?.key_set}
                    onClick={clearTavilyKey}
                  >
                    Clear key
                  </button>
                </div>
                {tavilyTest && (
                  <p className={`settings-meta${tavilyTest.ok ? "" : " settings-error"}`}>
                    {tavilyTest.detail}
                  </p>
                )}
              </section>

              <section className="settings-card">
                <div className="settings-cardhead">
                  <h2 className="settings-label">Brave Search</h2>
                  <span
                    className={`settings-pill${brave?.effective ? " on" : ""}`}
                    aria-label="Brave status"
                  >
                    <span className="dot" />
                    {brave === null
                      ? "…"
                      : !brave.wired
                        ? "Unavailable"
                        : brave.effective
                          ? "Active"
                          : !brave.enabled
                            ? "Off"
                            : !brave.key_present
                              ? "No key"
                              : brave.blocked === "key_rejected"
                                ? "Key rejected"
                                : brave.blocked === "credit_spent"
                                  ? "Out of credit"
                                  : "Budget reached"}
                  </span>
                </div>
                <p className="settings-meta">
                  Searches go SearXNG first, then Brave, then Tavily. Stops for the month at the
                  budget. The count resets on the 1st (UTC), but Brave's free credit may reset on
                  your billing date instead — keep the budget under the free credit. Get a key from
                  the{" "}
                  <a
                    href="https://api-dashboard.search.brave.com/app/keys"
                    target="_blank"
                    rel="noreferrer"
                  >
                    Brave dashboard
                  </a>
                  , paste it and Save &amp; test. The key is stored on the server and never shown
                  again.
                </p>
                {brave !== null && (
                  <p className="settings-meta" aria-label="Brave usage">
                    Used {brave.used_this_month} of {brave.budget} this month.
                  </p>
                )}
                {brave?.last_error && (
                  <p className="settings-meta settings-error" aria-label="Brave health">
                    {brave.last_error}
                    {brave.last_error_at &&
                      ` since ${new Date(brave.last_error_at).toLocaleString()}`}
                    .
                  </p>
                )}
                <div className="settings-switch-row">
                  <span className="settings-meta" style={{ margin: 0 }}>
                    Enable the tier
                  </span>
                  <button
                    type="button"
                    role="switch"
                    aria-label="Enable Brave"
                    aria-checked={brave?.enabled ?? false}
                    className={`settings-switch${brave?.enabled ? " on" : ""}`}
                    disabled={brave === null || !brave.wired}
                    onClick={toggleBrave}
                  >
                    <span className="knob" />
                  </button>
                </div>
                <label className="settings-field">
                  Monthly budget (queries)
                  <input
                    type="number"
                    inputMode="numeric"
                    min={1}
                    max={100000}
                    step={1}
                    value={braveBudget}
                    disabled={brave === null}
                    onChange={(e) => setBraveBudget(e.target.value)}
                    onBlur={commitBraveBudget}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") commitBraveBudget();
                    }}
                  />
                </label>
                <label className="settings-field">
                  Brave API key
                  <input
                    type="password"
                    autoComplete="off"
                    placeholder={
                      brave?.key_source === "stored"
                        ? "•••••• (saved)"
                        : brave?.key_source === "env"
                          ? "•••••• (from server config)"
                          : "BSA…"
                    }
                    value={braveKey}
                    onChange={(e) => setBraveKey(e.target.value)}
                  />
                </label>
                <div className="settings-actions">
                  <button
                    type="button"
                    className="seg"
                    aria-label="Save & test Brave key"
                    disabled={
                      braveTesting || (!braveKey.trim() && !(brave?.enabled && brave.key_present))
                    }
                    onClick={saveAndTestBrave}
                  >
                    {braveTesting ? "Testing…" : "Save & test"}
                  </button>
                  <button
                    type="button"
                    className="seg"
                    aria-label="Clear Brave key"
                    disabled={brave?.key_source !== "stored"}
                    onClick={clearBraveKey}
                  >
                    Clear key
                  </button>
                </div>
                <p className="settings-meta">
                  A test spends one real query and counts toward the budget.
                </p>
                {braveError && <p className="settings-meta settings-error">{braveError}</p>}
                {braveTest && (
                  <p className={`settings-meta${braveTest.ok ? "" : " settings-error"}`}>
                    {braveTest.detail}
                  </p>
                )}
              </section>

              <section className="settings-card">
                <h2 className="settings-label">Browser agent</h2>
                <p className="settings-meta">
                  how the assistant drives a web page it has to use (a location picker, a search
                  box). fast takes several steps per decision and reads the answer in the same call;
                  classic is the earlier one-step-at-a-time loop, kept as a fallback if fast gets a
                  site wrong. applies to the next browse.
                </p>
                <div className="theme-picker" aria-label="Browser agent">
                  {(
                    [
                      ["fast", "Fast"],
                      ["b1", "Classic"],
                    ] as const
                  ).map(([loop, label]) => (
                    <button
                      key={loop}
                      type="button"
                      aria-pressed={browseLoop === loop}
                      className={`seg${browseLoop === loop ? " seg-on" : ""}`}
                      disabled={browseLoop === null}
                      onClick={() => pickBrowseLoop(loop)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </section>
            </>
          )}
          {category === "connections" && (
            <>
              <JControlCard />

              <section className="settings-card">
                <h2 className="settings-label">Gmail (Archivist)</h2>
                <p className="settings-meta">
                  connects the Archivist agent to your Gmail so it can organize your mail. Paste the
                  OAuth Client ID and secret from your Google Cloud "Web application" client, Save,
                  then Connect to approve access. The Archivist reads, labels and archives — it
                  never deletes. Secrets are stored on the server and never shown again. (A refresh
                  token from the bootstrap script can be pasted instead, if you prefer.)
                </p>
                <div className="settings-value" aria-label="Gmail connection status">
                  {gmail === null
                    ? "…"
                    : gmail.connected
                      ? "Connected"
                      : gmail.client_id_set || gmail.client_secret_set
                        ? "Credentials saved — not connected yet"
                        : "Not connected"}
                </div>
                <label className="settings-field">
                  Client ID
                  <input
                    type="text"
                    autoComplete="off"
                    placeholder={
                      gmail?.client_id_set ? "•••••• (saved)" : "…apps.googleusercontent.com"
                    }
                    value={gmailId}
                    onChange={(e) => setGmailId(e.target.value)}
                  />
                </label>
                <label className="settings-field">
                  Client secret
                  <input
                    type="password"
                    autoComplete="off"
                    placeholder={gmail?.client_secret_set ? "•••••• (saved)" : ""}
                    value={gmailSecret}
                    onChange={(e) => setGmailSecret(e.target.value)}
                  />
                </label>
                <label className="settings-field">
                  Refresh token
                  <input
                    type="password"
                    autoComplete="off"
                    placeholder={gmail?.refresh_token_set ? "•••••• (saved)" : ""}
                    value={gmailToken}
                    onChange={(e) => setGmailToken(e.target.value)}
                  />
                </label>
                <div className="settings-actions">
                  <button
                    type="button"
                    className="seg"
                    disabled={
                      gmailSaving || (!gmailId.trim() && !gmailSecret.trim() && !gmailToken.trim())
                    }
                    onClick={saveGmail}
                  >
                    {gmailSaving ? "Saving…" : "Save"}
                  </button>
                  <button
                    type="button"
                    className="seg"
                    disabled={!gmail?.client_id_set || !gmail?.client_secret_set}
                    onClick={connectGmail}
                  >
                    {gmail?.connected ? "Reconnect Gmail" : "Connect Gmail"}
                  </button>
                  <button
                    type="button"
                    className="seg"
                    disabled={!gmail?.connected}
                    onClick={testGmail}
                  >
                    Test connection
                  </button>
                </div>
                <p className="settings-meta">
                  Save your Client ID and secret, then Connect to approve access in Google — no need
                  to paste a refresh token by hand.
                </p>
                {gmailNotice && <p className="settings-meta">{gmailNotice}</p>}
                {gmailTest && (
                  <p className={`settings-meta${gmailTest.ok ? "" : " settings-error"}`}>
                    {gmailTest.detail}
                  </p>
                )}
              </section>

              <section className="settings-card">
                <h2 className="settings-label">Calendar feed</h2>
                <p className="settings-meta">
                  subscribe a calendar app to your appointments, read-only. the link carries
                  appointment titles from every domain — including health and finance — off your box
                  into whatever calendar subscribes, so keep it private; disable it to cut access
                  instantly.
                </p>
                {feed?.enabled && feedUrl ? (
                  <>
                    <input
                      className="feed-url"
                      readOnly
                      value={feedUrl}
                      aria-label="Calendar feed URL"
                      onFocus={(e) => e.currentTarget.select()}
                    />
                    <div className="settings-actions">
                      <button type="button" className="seg" onClick={copyFeed}>
                        {copied ? "Copied" : "Copy link"}
                      </button>
                      <button type="button" className="seg" onClick={generateFeed}>
                        Regenerate
                      </button>
                      <button type="button" className="btn-destructive" onClick={disableFeed}>
                        Disable
                      </button>
                    </div>
                  </>
                ) : (
                  <button
                    type="button"
                    className="seg"
                    onClick={generateFeed}
                    disabled={feed === null}
                  >
                    Generate link
                  </button>
                )}
              </section>
            </>
          )}
          {category === "access" && (
            <>
              <section className="settings-card">
                <h2 className="settings-label">Debug access (Claude)</h2>
                <p className="settings-meta">
                  mint a revocable, time-boxed token an assistant uses to iterate on prompts against
                  your local model, run read-only SQL, read logs, and switch model routing — live.
                  the token carries a key into your box, including health, finance, and location
                  data, so treat it like a password: share it only with a session you trust and
                  revoke it the moment you're done.
                </p>
                <div className="settings-actions" aria-label="New debug token">
                  <input
                    className="feed-url"
                    value={debugLabel}
                    placeholder="Label (e.g. Claude session)"
                    aria-label="Debug token label"
                    onChange={(e) => setDebugLabel(e.currentTarget.value)}
                  />
                  <div className="theme-picker" aria-label="Token lifetime">
                    {DEBUG_TTL_OPTIONS.map((opt) => (
                      <button
                        key={opt.hours}
                        type="button"
                        aria-pressed={debugTtl === opt.hours}
                        className={`seg${debugTtl === opt.hours ? " seg-on" : ""}`}
                        onClick={() => setDebugTtl(opt.hours)}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                  <button type="button" className="seg" onClick={mintDebugToken}>
                    Mint token
                  </button>
                </div>
                {debugError && <p className="settings-meta settings-error">{debugError}</p>}
                {mintedPayload && (
                  <>
                    <p className="settings-meta">
                      copy this now — it is shown once and can't be recovered. paste it to the
                      assistant.
                    </p>
                    <input
                      className="feed-url"
                      readOnly
                      value={mintedPayload}
                      aria-label="Debug token payload"
                      onFocus={(e) => e.currentTarget.select()}
                    />
                    <div className="settings-actions">
                      <button
                        type="button"
                        className="seg"
                        onClick={() => {
                          void navigator.clipboard?.writeText(mintedPayload);
                          setPayloadCopied(true);
                        }}
                      >
                        {payloadCopied ? "Copied" : "Copy token"}
                      </button>
                      <a
                        className="seg"
                        href={`/debug-console.html#${mintedPayload}`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        Open console
                      </a>
                      <button type="button" className="seg" onClick={() => setMintedPayload(null)}>
                        Done
                      </button>
                    </div>
                  </>
                )}
                {liveDebugTokens.length > 0 && (
                  <ul className="debug-token-list" aria-label="Debug tokens">
                    {liveDebugTokens.map((t) => {
                      const status = t.suspended_at ? "suspended" : "active";
                      return (
                        <li key={t.id} className="debug-token-row">
                          <div>
                            <span className="settings-value">{t.label}</span>
                            <span className={`debug-token-status debug-token-${status}`}>
                              {" "}
                              {status}
                            </span>
                            <p className="settings-meta">
                              {t.expires_at
                                ? `expires ${new Date(t.expires_at).toLocaleString()}`
                                : "no expiry"}
                              {t.last_used_at
                                ? ` · last used ${new Date(t.last_used_at).toLocaleString()}`
                                : " · never used"}
                            </p>
                          </div>
                          <div className="debug-token-actions">
                            {status === "active" ? (
                              <button
                                type="button"
                                className="seg"
                                onClick={() => suspendDebugToken(t.id)}
                              >
                                Suspend
                              </button>
                            ) : (
                              <button
                                type="button"
                                className="seg"
                                onClick={() => resumeDebugToken(t.id)}
                              >
                                Resume
                              </button>
                            )}
                            <button
                              type="button"
                              className="btn-destructive"
                              onClick={() =>
                                revoking === t.id ? revokeDebugToken(t.id) : setRevoking(t.id)
                              }
                              onBlur={() => setRevoking(null)}
                            >
                              {revoking === t.id ? "Tap to confirm" : "Revoke"}
                            </button>
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </section>

              <section className="settings-card">
                <h2 className="settings-label">Session</h2>
                <p className="settings-meta">{deviceLabel}</p>
                <button
                  type="button"
                  className="btn-destructive"
                  onClick={() => (confirmingLogout ? onLogout() : setConfirmingLogout(true))}
                  onBlur={() => setConfirmingLogout(false)}
                >
                  {confirmingLogout ? "Tap again to confirm" : "Log out"}
                </button>
                {/* Build stamp — the only reliable way to confirm which bundle a cached PWA is
                  actually running (a deploy/service-worker check). */}
                <p className="settings-meta settings-build">
                  build {BUILD_SHA}
                  {BUILD_TIME ? ` · ${new Date(BUILD_TIME).toLocaleString()}` : ""}
                </p>
              </section>
            </>
          )}
          {category === "devices" && (
            <>
              <section className="settings-card">
                <h2 className="settings-label">GrowBot priority</h2>
                <p className="settings-meta">
                  while a GrowBot creature is talking, the box pauses its background work (note
                  analysis, ingest, scheduled jobs) so the creature answers faster, for at most 20
                  minutes at a stretch with a 10-minute catch-up after. the work picks up a few
                  minutes after the creature goes quiet. on by default.
                </p>
                <div className="theme-picker" aria-label="GrowBot priority">
                  {[true, false].map((on) => (
                    <button
                      key={on ? "on" : "off"}
                      type="button"
                      aria-pressed={growbotPriority === on}
                      className={`seg${growbotPriority === on ? " seg-on" : ""}`}
                      disabled={growbotPriority === null}
                      onClick={() => pickGrowbotPriority(on)}
                    >
                      {on ? "On" : "Off"}
                    </button>
                  ))}
                </div>
              </section>
              <DevicesSettings />
            </>
          )}
          {category === "updates" && (
            <>
              <p className="settings-meta">
                what Ops → Update does besides deploying the latest code. the next update applies a
                change.
              </p>
              {UPDATE_OPTIONS.map((opt) => (
                <section key={opt.key} className="settings-card">
                  <h2 className="settings-label">{opt.title}</h2>
                  <p className="settings-meta">{opt.meta}</p>
                  <div className="theme-picker" aria-label={opt.title}>
                    {[true, false].map((on) => (
                      <button
                        key={on ? "on" : "off"}
                        type="button"
                        aria-pressed={updateFlags?.[opt.key] === on}
                        className={`seg${updateFlags?.[opt.key] === on ? " seg-on" : ""}`}
                        disabled={updateFlags === null}
                        onClick={() => pickUpdateFlag(opt.key, on)}
                      >
                        {on ? "On" : "Off"}
                      </button>
                    ))}
                  </div>
                </section>
              ))}
              {updatesError && (
                <p className="settings-meta" role="alert">
                  {updatesError}
                </p>
              )}
            </>
          )}
        </PageLayer>
      )}

      {readTextOpen && brainAnswerVoice && (
        <ReadTextScreen
          voice={brainAnswerVoice}
          fx={{
            speed: brainSpeed ?? 1,
            pitch: brainPitch ?? 0,
            chorus: brainChorus ?? false,
            robot: brainRobot ?? false,
          }}
          onClose={() => setReadTextOpen(false)}
        />
      )}
    </main>
  );
}

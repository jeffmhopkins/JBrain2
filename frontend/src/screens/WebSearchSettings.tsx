// Server settings → Web search: the box's own SearXNG first, then Brave (metered, with a
// monthly budget), then Tavily (the last resort, and a reader for pages the box can't open).
// Keys are stored on the box and never come back; the status reads are booleans and counts.
// See docs/plans/BROWSER_AGENT_PLAN.md B3 and docs/plans/TAVILY_FETCH_TIER_PLAN.md.

import { type ReactNode, useEffect, useState } from "react";
import {
  type BraveSettings,
  type BraveTestResult,
  type RedditSettings,
  type RedditTestResult,
  type TavilySettings,
  type TavilyTestResult,
  type TavilyUsage,
  api,
} from "../api/client";
import { SettingValue } from "../components/SettingsControls";
import { SettingLine, SettingsSub } from "../components/SettingsList";

export function useWebSearch() {
  const [tavily, setTavily] = useState<TavilySettings | null>(null);
  const [brave, setBrave] = useState<BraveSettings | null>(null);
  const [reddit, setReddit] = useState<RedditSettings | null>(null);
  useEffect(() => {
    let stale = false;
    api
      .getTavilySettings()
      .then((s) => {
        if (!stale) setTavily(s);
      })
      .catch(() => {});
    api
      .getBraveSettings()
      .then((s) => {
        if (!stale) setBrave(s);
      })
      .catch(() => {});
    api
      .getRedditSettings()
      .then((s) => {
        if (!stale) setReddit(s);
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, []);
  return { tavily, setTavily, brave, setBrave, reddit, setReddit };
}

export type WebSearch = ReturnType<typeof useWebSearch>;

export function tavilyStatus(t: TavilySettings | null): string {
  if (t === null) return "…";
  if (!t.wired) return "Unavailable";
  if (t.effective) {
    if (t.health === "quota") return "Out of credits";
    if (t.health === "key_rejected") return "Key rejected";
    return "Active";
  }
  return t.enabled ? "No key" : "Off";
}

/** "27 of 1000", or "27 credits" on an unlimited plan. */
export function creditsOf(u: TavilyUsage): string {
  return u.limit === null ? `${u.used} credits` : `${u.used} of ${u.limit}`;
}

export function braveStatus(b: BraveSettings | null): string {
  if (b === null) return "…";
  if (!b.wired) return "Unavailable";
  if (b.effective) return "Active";
  if (!b.enabled) return "Off";
  if (!b.key_present) return "No key";
  if (b.blocked === "key_rejected") return "Key rejected";
  if (b.blocked === "credit_spent") return "Out of credit";
  return "Budget reached";
}

/** The closed category's value: the engines a search can actually reach right now. */
export function webSummary(w: WebSearch): string {
  return ["SearXNG", w.brave?.effective && "Brave", w.tavily?.effective && "Tavily"]
    .filter(Boolean)
    .join(" · ");
}

function TierSwitch({
  label,
  on,
  disabled,
  onFlip,
}: {
  label: string;
  on: boolean;
  disabled: boolean;
  onFlip: () => void;
}): ReactNode {
  return (
    <div className="settings-switch-row">
      <span className="settings-meta" style={{ margin: 0 }}>
        Use it
      </span>
      <button
        type="button"
        role="switch"
        aria-label={label}
        aria-checked={on}
        className={`settings-switch${on ? " on" : ""}`}
        disabled={disabled}
        onClick={onFlip}
      >
        <span className="knob" />
      </button>
    </div>
  );
}

function BraveLine({ w }: { w: WebSearch }): ReactNode {
  const { brave } = w;
  const [key, setKey] = useState("");
  const [budget, setBudget] = useState(brave ? String(brave.budget) : "");
  const [testing, setTesting] = useState(false);
  const [test, setTest] = useState<BraveTestResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (brave) setBudget(String(brave.budget));
  }, [brave]);

  function failed(err: unknown) {
    setError(err instanceof Error ? `Couldn't save: ${err.message}` : "Couldn't save.");
  }
  function apply(s: BraveSettings) {
    setError(null);
    w.setBrave(s);
  }

  function toggle() {
    if (brave === null || !brave.wired) return;
    setTest(null);
    void api.updateBraveSettings({ enabled: !brave.enabled }).then(apply).catch(failed);
  }

  // Save a pasted key (if any), then spend one real query proving it, and re-read so the usage
  // counts the test. With Brave off the key still saves and the box answers that it is off.
  function saveAndTest() {
    const k = key.trim();
    setTest(null);
    setTesting(true);
    const saved = k
      ? api.updateBraveSettings({ api_key: k }).then((s) => {
          apply(s);
          setKey("");
        })
      : Promise.resolve();
    void saved
      .then(() => api.testBraveSettings())
      .then(setTest)
      .then(() => api.getBraveSettings())
      .then(apply)
      .catch(failed)
      .finally(() => setTesting(false));
  }

  function clearKey() {
    setTest(null);
    void api.updateBraveSettings({ api_key: "" }).then(apply).catch(failed);
  }

  // Saves on blur or Enter; anything but a whole number in range snaps back.
  function commitBudget() {
    if (brave === null) return;
    const n = Number(budget);
    if (!Number.isInteger(n) || n < 1 || n > 100000) {
      setBudget(String(brave.budget));
      return;
    }
    if (n === brave.budget) return;
    void api
      .updateBraveSettings({ monthly_budget: n })
      .then(apply)
      .catch((err: unknown) => {
        setBudget(String(brave.budget));
        failed(err);
      });
  }

  const status = braveStatus(brave);
  return (
    <SettingLine
      id="brave"
      title="Brave Search"
      value={
        <span aria-label="Brave status">
          {brave?.effective ? `${brave.used_this_month} of ${brave.budget}` : status}
        </span>
      }
      hint="Stops at the budget. The count resets on the 1st (UTC), but Brave's free credit may reset on your billing date: keep the budget under it. A test spends one real query."
    >
      <p className="settings-meta">
        Status: {status}.{" "}
        {brave !== null && (
          <span aria-label="Brave usage">
            Used {brave.used_this_month} of {brave.budget} this month.
          </span>
        )}
      </p>
      {brave?.last_error && (
        <p className="settings-meta settings-error" aria-label="Brave health">
          {brave.last_error}
          {brave.last_error_at && ` since ${new Date(brave.last_error_at).toLocaleString()}`}.
        </p>
      )}
      <TierSwitch
        label="Enable Brave"
        on={brave?.enabled ?? false}
        disabled={brave === null || !brave.wired}
        onFlip={toggle}
      />
      <label className="settings-field">
        Monthly budget (queries)
        <input
          type="number"
          inputMode="numeric"
          min={1}
          max={100000}
          step={1}
          value={budget}
          disabled={brave === null}
          onChange={(e) => setBudget(e.target.value)}
          onBlur={commitBudget}
          onKeyDown={(e) => {
            if (e.key === "Enter") commitBudget();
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
          value={key}
          onChange={(e) => setKey(e.target.value)}
        />
      </label>
      <div className="settings-actions">
        <button
          type="button"
          className="seg"
          aria-label="Save & test Brave key"
          disabled={testing || (!key.trim() && !(brave?.enabled && brave.key_present))}
          onClick={saveAndTest}
        >
          {testing ? "Testing…" : "Save & test"}
        </button>
        <button
          type="button"
          className="seg"
          aria-label="Clear Brave key"
          disabled={brave?.key_source !== "stored"}
          onClick={clearKey}
        >
          Clear key
        </button>
      </div>
      <p className="settings-meta">
        Get a key from the{" "}
        <a href="https://api-dashboard.search.brave.com/app/keys" target="_blank" rel="noreferrer">
          Brave dashboard
        </a>
        .
      </p>
      {error && <p className="settings-meta settings-error">{error}</p>}
      {test && <p className={`settings-meta${test.ok ? "" : " settings-error"}`}>{test.detail}</p>}
    </SettingLine>
  );
}

function TavilyLine({ w }: { w: WebSearch }): ReactNode {
  const { tavily } = w;
  const [key, setKey] = useState("");
  const [testing, setTesting] = useState(false);
  const [test, setTest] = useState<TavilyTestResult | null>(null);

  function toggle() {
    if (tavily === null || !tavily.wired) return;
    setTest(null);
    void api.updateTavilySettings({ enabled: !tavily.enabled }).then(w.setTavily);
  }

  // One tap saves a pasted key and proves it; with no new key it re-tests the stored one.
  function saveAndTest() {
    const k = key.trim();
    setTest(null);
    setTesting(true);
    const saved = k
      ? api.updateTavilySettings({ api_key: k }).then((s) => {
          w.setTavily(s);
          setKey("");
        })
      : Promise.resolve();
    void saved
      .then(() => api.testTavilySettings())
      .then(setTest)
      .finally(() => setTesting(false));
  }

  function clearKey() {
    setTest(null);
    void api.updateTavilySettings({ clear_key: true }).then(w.setTavily);
  }

  return (
    <SettingLine
      id="tavily"
      title="Tavily"
      value={
        <span aria-label="Tavily status">
          {tavily?.effective && tavily.health === "ok" && tavily.usage
            ? creditsOf(tavily.usage)
            : tavilyStatus(tavily)}
        </span>
      }
      hint="Last resort for search, and reads pages the box can't: bot walls, paywalls, script-only sites. Credits are Tavily's own count for your billing cycle; a deeper search or a longer page costs more than one."
    >
      {tavily?.key_set && (tavily.usage || tavily.usage_error) && (
        <p className="settings-meta" aria-label="Tavily usage">
          {tavily.usage
            ? `Used ${tavily.usage.limit === null ? tavily.usage.used : creditsOf(tavily.usage)} credits this billing cycle${
                tavily.usage.plan ? ` on the ${tavily.usage.plan} plan` : ""
              }${tavily.usage.paygo_used ? `, plus ${tavily.usage.paygo_used} pay-as-you-go` : ""}.`
            : `Usage unavailable: ${tavily.usage_error}.`}
        </p>
      )}
      {tavily?.effective && tavily.health !== "ok" && (
        <p className="settings-meta settings-error" aria-label="Tavily health">
          {tavily.health_detail || "Tavily is failing"}
          {tavily.health_since && ` since ${new Date(tavily.health_since).toLocaleString()}`}.{" "}
          {tavily.health === "rate_limited"
            ? "It should clear within a minute."
            : "Web search is using the box's own engines until this clears."}
        </p>
      )}
      <TierSwitch
        label="Enable Tavily"
        on={tavily?.enabled ?? false}
        disabled={tavily === null || !tavily.wired}
        onFlip={toggle}
      />
      <label className="settings-field">
        API key
        <input
          type="password"
          autoComplete="off"
          placeholder={tavily?.key_set ? "•••••• (saved)" : "tvly-…"}
          value={key}
          onChange={(e) => setKey(e.target.value)}
        />
      </label>
      <div className="settings-actions">
        <button
          type="button"
          className="seg"
          disabled={testing || !tavily?.enabled || (!key.trim() && !tavily?.key_set)}
          onClick={saveAndTest}
        >
          {testing ? "Testing…" : "Save & test"}
        </button>
        <button type="button" className="seg" disabled={!tavily?.key_set} onClick={clearKey}>
          Clear key
        </button>
      </div>
      {test && <p className={`settings-meta${test.ok ? "" : " settings-error"}`}>{test.detail}</p>}
    </SettingLine>
  );
}

function RedditLine({ w }: { w: WebSearch }): ReactNode {
  const { reddit } = w;
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState("");
  const [testing, setTesting] = useState(false);
  const [test, setTest] = useState<RedditTestResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  function failed(err: unknown) {
    setError(err instanceof Error ? `Couldn't save: ${err.message}` : "Couldn't save.");
  }

  // Saves whichever half was typed, then proves the pair with one token and one post.
  function saveAndTest() {
    const id = clientId.trim();
    const sec = secret.trim();
    setTest(null);
    setError(null);
    setTesting(true);
    const saved =
      id || sec
        ? api
            .updateRedditSettings({
              ...(id ? { client_id: id } : {}),
              ...(sec ? { secret: sec } : {}),
            })
            .then((s) => {
              w.setReddit(s);
              setClientId("");
              setSecret("");
            })
        : Promise.resolve();
    void saved
      .then(() =>
        // The save already landed; a test that can't run is reported as itself.
        api
          .testRedditSettings()
          .catch(() => ({ ok: false, detail: "Saved, but the test couldn't run. Try again." })),
      )
      .then(setTest)
      .catch(failed)
      .finally(() => setTesting(false));
  }

  function clear() {
    setTest(null);
    void api.updateRedditSettings({ client_id: "", secret: "" }).then(w.setReddit).catch(failed);
  }

  const status = reddit === null ? "…" : reddit.configured ? "Key saved" : "No key";
  return (
    <SettingLine
      id="reddit"
      title="Reddit"
      value={<span aria-label="Reddit status">{status}</span>}
      hint="With your own approved Reddit app, Reddit threads, subreddits and searches are read through Reddit's official API instead of its pages, which block the box."
    >
      <label className="settings-field">
        Client ID
        <input
          type="text"
          autoComplete="off"
          placeholder={reddit?.client_id || "Shown under your app's name"}
          value={clientId}
          onChange={(e) => setClientId(e.target.value)}
        />
      </label>
      <label className="settings-field">
        Secret
        <input
          type="password"
          autoComplete="off"
          placeholder={reddit?.secret_present ? "•••••• (saved)" : "The app's secret"}
          value={secret}
          onChange={(e) => setSecret(e.target.value)}
        />
      </label>
      <div className="settings-actions">
        <button
          type="button"
          className="seg"
          aria-label="Save & test Reddit key"
          disabled={testing || (!clientId.trim() && !secret.trim() && !reddit?.configured)}
          onClick={saveAndTest}
        >
          {testing ? "Testing…" : "Save & test"}
        </button>
        <button
          type="button"
          className="seg"
          aria-label="Clear Reddit key"
          disabled={!reddit?.client_id && !reddit?.secret_present}
          onClick={clear}
        >
          Clear
        </button>
      </div>
      <p className="settings-meta">
        Create a "script" app at{" "}
        <a href="https://www.reddit.com/prefs/apps" target="_blank" rel="noreferrer">
          reddit.com/prefs/apps
        </a>
        . Reddit reviews new apps before the key works.
      </p>
      {error && <p className="settings-meta settings-error">{error}</p>}
      {test && <p className={`settings-meta${test.ok ? "" : " settings-error"}`}>{test.detail}</p>}
    </SettingLine>
  );
}

export function WebSearchLines({ w }: { w: WebSearch }): ReactNode {
  return (
    <>
      <SettingsSub
        title="Searched in this order"
        sub="The box's own SearXNG, then Brave, then Tavily."
      />
      <SettingValue
        title="SearXNG"
        sub="Always on. Runs on the box, costs nothing."
        value="On the box"
      />
      <BraveLine w={w} />
      <TavilyLine w={w} />
      <SettingsSub title="Read through their API" sub="Sites that block the box's reader." />
      <RedditLine w={w} />
    </>
  );
}

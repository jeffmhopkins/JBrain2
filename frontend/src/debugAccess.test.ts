import { describe, expect, it } from "vitest";
import type { DebugToken } from "./api/client";
import { defaultTokenLabel, isLiveToken, tokenWhen } from "./debugAccess";

const NOW = Date.parse("2026-12-22T21:34:00Z");
const tok = (over: Partial<DebugToken> = {}): DebugToken => ({
  id: "a",
  label: "x",
  created_at: "2026-12-22T00:00:00Z",
  expires_at: "2026-12-23T16:41:00Z",
  last_used_at: null,
  revoked_at: null,
  suspended_at: null,
  ...over,
});

describe("tokenWhen", () => {
  it("says hours left and never used", () => {
    expect(tokenWhen(tok(), NOW)).toBe("expires in 19h · never used");
  });
  it("says minutes since last use", () => {
    expect(tokenWhen(tok({ last_used_at: "2026-12-22T20:53:00Z" }), NOW)).toBe(
      "expires in 19h · used 41 min ago",
    );
  });
  it("says days for a long token and yesterday for an old use", () => {
    const t = tok({ expires_at: "2026-12-29T00:00:00Z", last_used_at: "2026-12-21T12:00:00Z" });
    expect(tokenWhen(t, NOW)).toBe("expires in 6 days · used yesterday");
  });
  it("gives a date for a use older than two days", () => {
    const t = tok({ last_used_at: "2026-12-10T12:00:00Z" });
    expect(tokenWhen(t, NOW)).toMatch(/^expires in 19h · used Dec 10$/);
  });
  it("says just now and under a minute", () => {
    const t = tok({ expires_at: "2026-12-22T21:34:30Z", last_used_at: "2026-12-22T21:33:50Z" });
    expect(tokenWhen(t, NOW)).toBe("expires in under a minute · used just now");
  });
  it("marks a suspended token off and drops the use", () => {
    expect(tokenWhen(tok({ suspended_at: "2026-12-22T00:00:00Z" }), NOW)).toBe(
      "off · expires in 19h",
    );
  });
  it("handles no expiry", () => {
    expect(tokenWhen(tok({ expires_at: null }), NOW)).toBe("no expiry · never used");
  });
});

describe("isLiveToken", () => {
  it("drops revoked and expired tokens", () => {
    expect(isLiveToken(tok(), NOW)).toBe(true);
    expect(isLiveToken(tok({ revoked_at: "2026-12-22T00:00:00Z" }), NOW)).toBe(false);
    expect(isLiveToken(tok({ expires_at: "2026-12-22T00:00:00Z" }), NOW)).toBe(false);
    expect(isLiveToken(tok({ expires_at: null }), NOW)).toBe(true);
  });
});

describe("defaultTokenLabel", () => {
  it("names the token for when it was made", () => {
    expect(defaultTokenLabel(new Date(2026, 11, 22, 21, 31))).toMatch(/^Claude · Dec 22, /);
  });
});

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { chatReadsAloud } from "../screens/HomeScreen";
import { ReadAloudSwitch } from "./ChatPanel";
import type { AgentSession } from "./types";

const CHAT: AgentSession = {
  id: "s1",
  title: "Dinner",
  status: "active",
  agent: "jerv",
  domain_scopes: [],
  subject_ids: [],
  created_at: "2026-12-31T00:00:00Z",
  last_active_at: "2026-12-31T01:00:00Z",
};

describe("a chat's Read answers aloud", () => {
  it("reads on when an older box sends no value, and a tap turns this chat off", () => {
    const setPolicy = vi.fn();
    render(<ReadAloudSwitch chat={CHAT} setPolicy={setPolicy} />);
    const sw = screen.getByRole("switch", { name: "Read answers aloud in this chat" });
    expect(sw).toHaveAttribute("aria-checked", "true");
    fireEvent.click(sw);
    expect(setPolicy).toHaveBeenCalledWith("s1", { read_aloud: false });
  });

  it("an off chat says the wall stays quiet, and a tap turns it back on", () => {
    const setPolicy = vi.fn();
    render(<ReadAloudSwitch chat={{ ...CHAT, read_aloud: false }} setPolicy={setPolicy} />);
    expect(screen.getByText(/the wall stays quiet/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch"));
    expect(setPolicy).toHaveBeenCalledWith("s1", { read_aloud: true });
  });
});

describe("which chat's switch the open chat reads by", () => {
  const off = { ...CHAT, read_aloud: false };
  const helper = { ...CHAT, id: "h1", parent_session_id: "s1", read_aloud: true };
  it("its own, a helper's parent's, and a note's conversation always reads", () => {
    expect(chatReadsAloud(false, off, [off])).toBe(false);
    expect(chatReadsAloud(false, helper, [off, helper])).toBe(false);
    expect(chatReadsAloud(true, off, [off])).toBe(true);
    expect(chatReadsAloud(false, null, [])).toBe(true);
  });
});

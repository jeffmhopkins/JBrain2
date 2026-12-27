import { act, render } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  JUMP_WAIT_MS,
  clearWatchJump,
  pendingWatchJump,
  pushedWatch,
  requestWatchJump,
  useWatchJump,
} from "./watchJump";

function Chat({
  session,
  receipt,
  onLand,
}: {
  session: string;
  receipt: boolean;
  onLand: () => void;
}) {
  const [el, setEl] = useState<HTMLElement | null>(null);
  useWatchJump(el, session, receipt ? 2 : 1, onLand);
  return (
    <section ref={setEl}>
      <div data-msg="0">set it up</div>
      {receipt ? (
        <div className="wr-card" data-watch="wa1">
          receipt
        </div>
      ) : null}
    </section>
  );
}

beforeEach(() => {
  vi.useFakeTimers();
  clearWatchJump();
});
afterEach(() => vi.useRealTimers());

describe("the jump to a watch", () => {
  it("waits for its chat, then lands on the receipt that names the watch once", () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    const land = vi.fn();
    requestWatchJump("s1", "wa1");
    expect(pendingWatchJump("s2")).toBeNull();
    expect(pendingWatchJump("s1")).toBe("wa1");
    const view = render(<Chat session="s1" receipt={false} onLand={land} />);
    act(() => vi.advanceTimersByTime(500));
    expect(land).not.toHaveBeenCalled();
    view.rerender(<Chat session="s1" receipt onLand={land} />);
    act(() => vi.advanceTimersByTime(300));
    expect(land).toHaveBeenCalledTimes(1);
    expect(scroll).toHaveBeenCalledTimes(1);
    expect(document.querySelector("[data-watch]")?.classList.contains("msg-flash")).toBe(true);
    expect(pendingWatchJump("s1")).toBeNull();
  });

  it("gives up after a while, so a late chat isn't pulled away", () => {
    requestWatchJump("s1", "wa1");
    expect(pendingWatchJump("s1", Date.now() + JUMP_WAIT_MS + 1)).toBeNull();
    expect(pendingWatchJump("s1")).toBeNull();
  });

  it("finds the watch a push was about: pushed after the chat's last turn", () => {
    const rows = [
      { id: "a", session_id: "s1", last_push_at: "2026-12-27T17:00:00Z" },
      { id: "b", session_id: "s1", last_push_at: "2026-12-27T17:10:00Z" },
      { id: "c", session_id: "s2", last_push_at: "2026-12-27T17:30:00Z" },
      { id: "d", session_id: "s1", last_push_at: null },
    ];
    expect(pushedWatch(rows, "s1", "2026-12-27T16:00:00Z")).toBe("b");
    // A turn after the push (a wake's) lands at the chat's foot instead.
    expect(pushedWatch(rows, "s1", "2026-12-27T17:20:00Z")).toBeNull();
    expect(pushedWatch(rows, "s3", "2026-12-27T16:00:00Z")).toBeNull();
    // A chats list that failed to load (or lacks the chat) gives no "since": no guess.
    expect(pushedWatch(rows, "s1", undefined)).toBeNull();
  });
});

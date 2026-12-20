import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { Dialog } from "./Dialog";
import { Sheet } from "./Sheet";
import { OverlayRootContext } from "./overlayRoot";

function Surface({ root }: { root: HTMLElement | null }) {
  return (
    <OverlayRootContext.Provider value={root}>
      <main aria-label="scroller">
        <Sheet title="A sheet" onClose={vi.fn()}>
          <p>sheet body</p>
        </Sheet>
        <Dialog title="A confirm" confirmLabel="Do it" onConfirm={vi.fn()} onCancel={vi.fn()}>
          dialog body
        </Dialog>
      </main>
    </OverlayRootContext.Provider>
  );
}

describe("overlay root", () => {
  it("mounts a sheet and a confirm in the named root, out of the scroller they opened in", () => {
    const root = document.createElement("div");
    document.body.append(root);
    render(<Surface root={root} />);
    const scroller = screen.getByLabelText("scroller");
    // A scroller may be transformed, and a fixed overlay inside one is placed against it.
    expect(scroller.querySelector(".sheet-scrim, .dialog-scrim")).toBeNull();
    expect(root.querySelector(".sheet-scrim")?.textContent).toContain("sheet body");
    expect(root.querySelector(".dialog-scrim")?.textContent).toContain("dialog body");
    root.remove();
  });

  it("renders them in place where no root is named", () => {
    render(<Surface root={null} />);
    const scroller = screen.getByLabelText("scroller");
    expect(scroller.querySelector(".sheet-scrim")).not.toBeNull();
    expect(scroller.querySelector(".dialog-scrim")).not.toBeNull();
  });
});

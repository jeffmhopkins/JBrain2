import { fireEvent, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { closeTopModalLayer } from "../../backLayers";
import { Lightbox } from "./Lightbox";

afterEach(() => {
  vi.restoreAllMocks();
});

// jsdom's default viewport is 1024×768, so the flex-centered image's center sits at
// (512, 384) — the anchor the zoom math is measured against.
function transform(): { x: number; y: number; scale: number } {
  const img = document.querySelector(".fb-lightbox-img") as HTMLElement;
  const m = img.style.transform.match(/translate\((-?[\d.]+)px, (-?[\d.]+)px\) scale\(([\d.]+)\)/);
  if (!m) throw new Error(`unexpected transform: ${img.style.transform}`);
  return { x: Number(m[1]), y: Number(m[2]), scale: Number(m[3]) };
}

describe("Lightbox", () => {
  it("closes on the platform back gesture while open, and not after", () => {
    const onClose = vi.fn();
    const { unmount } = render(<Lightbox src="/img.png" alt="x" onClose={onClose} />);
    // Back pops the topmost modal layer: an open photo must be that layer, or back on an
    // opened chat attachment did nothing (owner, 2026-12-27).
    expect(closeTopModalLayer()).toBe(true);
    expect(onClose).toHaveBeenCalledTimes(1);
    unmount();
    expect(closeTopModalLayer()).toBe(false);
  });

  it("zooms in place when the cursor is at the image center", () => {
    render(<Lightbox src="/img.png" alt="x" onClose={() => {}} />);
    const overlay = document.querySelector(".fb-lightbox") as HTMLElement;
    fireEvent.wheel(overlay, { deltaY: -100, clientX: 512, clientY: 384 });
    const t = transform();
    expect(t.scale).toBeCloseTo(1.15, 5);
    expect(t.x).toBeCloseTo(0, 5);
    expect(t.y).toBeCloseTo(0, 5);
  });

  it("anchors an off-center wheel zoom so that point stays put", () => {
    render(<Lightbox src="/img.png" alt="x" onClose={() => {}} />);
    const overlay = document.querySelector(".fb-lightbox") as HTMLElement;
    // 200px right + 100px below center → the translate shifts by delta*(1 - k),
    // k = 1.15: x = 200·(1−1.15) = −30, y = 100·(1−1.15) = −15. The point under the
    // cursor stays fixed (the bug was anchoring off the viewport origin instead).
    fireEvent.wheel(overlay, { deltaY: -100, clientX: 712, clientY: 484 });
    const t = transform();
    expect(t.scale).toBeCloseTo(1.15, 5);
    expect(t.x).toBeCloseTo(-30, 5);
    expect(t.y).toBeCloseTo(-15, 5);
  });

  it("closes on Escape", () => {
    const onClose = vi.fn();
    render(<Lightbox src="/img.png" alt="x" onClose={onClose} />);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  describe("as a gallery", () => {
    const items = [
      { src: "/a.png", alt: "first" },
      { src: "/b.png", alt: "second" },
      { src: "/c.png", alt: "third" },
    ];
    const img = () => document.querySelector(".fb-lightbox-img") as HTMLImageElement;
    const overlay = () => document.querySelector(".fb-lightbox") as HTMLElement;
    function swipe(dx: number, dy: number): void {
      fireEvent.pointerDown(overlay(), { pointerId: 1, clientX: 500, clientY: 400 });
      fireEvent.pointerMove(overlay(), { pointerId: 1, clientX: 500 + dx, clientY: 400 + dy });
      fireEvent.pointerUp(overlay(), { pointerId: 1, clientX: 500 + dx, clientY: 400 + dy });
    }

    it("opens at the tapped still and says where it is", () => {
      render(<Lightbox src="/b.png" alt="second" items={items} startIndex={1} onClose={vi.fn()} />);
      expect(img()).toHaveAttribute("src", "/b.png");
      expect(document.querySelector(".fb-lightbox-count")?.textContent).toBe("2 / 3");
    });

    it("pages with a sideways swipe, in order, without wrapping", () => {
      const onClose = vi.fn();
      render(<Lightbox src="/a.png" alt="first" items={items} onClose={onClose} />);
      swipe(80, 0); // rightward at the first: nothing before it
      expect(img()).toHaveAttribute("src", "/a.png");
      swipe(-80, 5);
      expect(img()).toHaveAttribute("src", "/b.png");
      swipe(-80, 0);
      swipe(-80, 0); // past the last: stays
      expect(img()).toHaveAttribute("src", "/c.png");
      expect(document.querySelector(".fb-lightbox-count")?.textContent).toBe("3 / 3");
      swipe(90, 0);
      expect(img()).toHaveAttribute("src", "/b.png");
      // A swipe is not a backdrop tap: the viewer stays open.
      fireEvent.click(overlay());
      expect(onClose).not.toHaveBeenCalled();
    });

    it("ignores a short drag, and pans rather than pages when zoomed", () => {
      render(<Lightbox src="/a.png" alt="first" items={items} onClose={vi.fn()} />);
      swipe(-20, 0);
      expect(img()).toHaveAttribute("src", "/a.png");
      fireEvent.wheel(overlay(), { deltaY: -100, clientX: 512, clientY: 384 });
      swipe(-200, 0);
      expect(img()).toHaveAttribute("src", "/a.png");
    });

    it("eases only the spring-back of a short swipe, never a zoom", () => {
      render(<Lightbox src="/a.png" alt="first" items={items} onClose={vi.fn()} />);
      fireEvent.wheel(overlay(), { deltaY: -100, clientX: 512, clientY: 384 });
      expect(img().classList.contains("spring")).toBe(false);
      fireEvent.wheel(overlay(), { deltaY: 100, clientX: 512, clientY: 384 });
      swipe(-20, 0);
      expect(img().classList.contains("spring")).toBe(true);
      fireEvent.pointerDown(overlay(), { pointerId: 2, clientX: 500, clientY: 400 });
      expect(img().classList.contains("spring")).toBe(false);
    });

    it("doesn't swipe a drag that starts on a button", () => {
      const { getByRole } = render(
        <Lightbox src="/a.png" alt="first" items={items} onClose={vi.fn()} />,
      );
      const next = getByRole("button", { name: "Next image" });
      fireEvent.pointerDown(next, { pointerId: 1, clientX: 900, clientY: 400 });
      fireEvent.pointerUp(next, { pointerId: 1, clientX: 700, clientY: 400 });
      expect(img()).toHaveAttribute("src", "/a.png");
    });

    it("pages with the arrow keys and the side buttons", () => {
      const { getByRole, queryByRole } = render(
        <Lightbox src="/a.png" alt="first" items={items} onClose={vi.fn()} />,
      );
      expect(queryByRole("button", { name: "Previous image" })).toBeNull();
      fireEvent.click(getByRole("button", { name: "Next image" }));
      expect(img()).toHaveAttribute("src", "/b.png");
      fireEvent.keyDown(window, { key: "ArrowRight" });
      expect(img()).toHaveAttribute("src", "/c.png");
      expect(queryByRole("button", { name: "Next image" })).toBeNull();
      fireEvent.keyDown(window, { key: "ArrowLeft" });
      expect(img()).toHaveAttribute("src", "/b.png");
    });

    it("shows the caller's footer for the still on screen, and typing in it never pages", () => {
      const onClose = vi.fn();
      const { getByLabelText, getByText } = render(
        <Lightbox
          src="/a.png"
          alt="first"
          items={items}
          onClose={onClose}
          footer={(i) => <input aria-label="Name" defaultValue={`still ${i}`} />}
        />,
      );
      expect(getByLabelText("Name")).toHaveValue("still 0");
      fireEvent.keyDown(getByLabelText("Name"), { key: "ArrowRight" });
      fireEvent.keyDown(getByLabelText("Name"), { key: "Escape" });
      expect(img()).toHaveAttribute("src", "/a.png");
      expect(onClose).not.toHaveBeenCalled();
      fireEvent.keyDown(window, { key: "ArrowRight" });
      expect(img()).toHaveAttribute("src", "/b.png");
      expect(getByText((_, el) => el?.getAttribute("aria-label") === "Name")).toBeTruthy();
    });
  });

  it("never swipes or zooms from inside the caller's footer", () => {
    const onClose = vi.fn();
    const { getByLabelText } = render(
      <Lightbox
        src="/img.png"
        alt="x"
        onClose={onClose}
        footer={() => <textarea aria-label="Note" />}
      />,
    );
    const note = getByLabelText("Note");
    fireEvent.wheel(note, { deltaY: -100, clientX: 512, clientY: 384 });
    expect(transform().scale).toBe(1);
    fireEvent.pointerDown(note, { pointerId: 1, clientX: 500, clientY: 300 });
    fireEvent.pointerUp(note, { pointerId: 1, clientX: 505, clientY: 420 });
    expect(onClose).not.toHaveBeenCalled();
  });

  it("closes on a swipe down, and not on a swipe up", () => {
    const onClose = vi.fn();
    render(<Lightbox src="/img.png" alt="x" onClose={onClose} />);
    const overlay = document.querySelector(".fb-lightbox") as HTMLElement;
    fireEvent.pointerDown(overlay, { pointerId: 1, clientX: 500, clientY: 400 });
    fireEvent.pointerUp(overlay, { pointerId: 1, clientX: 505, clientY: 300 });
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.pointerDown(overlay, { pointerId: 1, clientX: 500, clientY: 300 });
    fireEvent.pointerUp(overlay, { pointerId: 1, clientX: 505, clientY: 420 });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("shows no counter or paging for a single image", () => {
    render(<Lightbox src="/img.png" alt="x" onClose={vi.fn()} />);
    expect(document.querySelector(".fb-lightbox-count")).toBeNull();
    expect(document.querySelector(".fb-lightbox-nav")).toBeNull();
  });
});

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { setYouTubeLookups } from "../api/client";
import { LinkHostContext, Markdown } from "./markdown";

afterEach(() => {
  vi.unstubAllGlobals();
  setYouTubeLookups(true);
});

function stubMeta(title: string | null) {
  const fetchMock = vi.fn(async () =>
    title === null
      ? new Response("{}", { status: 404 })
      : new Response(JSON.stringify({ title, author: "NASASpaceflight" }), { status: 200 }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("YouTube link cards", () => {
  it("cards a bare link under its list item, with the on-box title and thumbnail", async () => {
    const fetchMock = stubMeta("Starship Flight 16 pad cam");
    const { container } = render(
      <Markdown text={"- **Pad cam**: https://www.youtube.com/watch?v=Ab3_-Ab3_-1\n- other"} />,
    );
    const li = container.querySelector("li") as HTMLElement;
    const card = li.querySelector(".md-yt") as HTMLElement;
    expect(card).not.toBeNull();
    // The bare URL is a link too, short until tapped.
    expect(li.querySelector("button.md-link-short")?.getAttribute("title")).toBe(
      "https://www.youtube.com/watch?v=Ab3_-Ab3_-1",
    );
    expect(card.querySelector("img")?.getAttribute("src")).toBe(
      "/api/agent/youtube/Ab3_-Ab3_-1/thumbnail",
    );
    expect(await screen.findByText("Starship Flight 16 pad cam")).toBeTruthy();
    expect(screen.getByText("NASASpaceflight")).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith("/api/agent/youtube/Ab3_-Ab3_-1", expect.anything());
    // Nothing loads from YouTube until a tap.
    expect(container.querySelector("iframe")).toBeNull();
  });

  it("plays in place from the cookieless host on tap, one video at a time", async () => {
    stubMeta(null);
    const { container } = render(
      <Markdown
        text={"First https://youtu.be/Ab3_-Ab3_-2?t=90\n\nSecond https://youtu.be/Ab3_-Ab3_-3"}
      />,
    );
    const buttons = await screen.findAllByRole("button", { name: /^Play / });
    expect(buttons).toHaveLength(2);
    act(() => {
      fireEvent.click(buttons[0] as HTMLElement);
    });
    let frames = container.querySelectorAll("iframe");
    expect(frames).toHaveLength(1);
    const src = new URL((frames[0] as HTMLIFrameElement).src);
    expect(src.origin).toBe("https://www.youtube-nocookie.com");
    expect(src.pathname).toBe("/embed/Ab3_-Ab3_-2");
    expect(src.searchParams.get("start")).toBe("90");
    act(() => {
      fireEvent.click(screen.getByRole("button", { name: /^Play / }));
    });
    frames = container.querySelectorAll("iframe");
    expect(frames).toHaveLength(1);
    expect((frames[0] as HTMLIFrameElement).src).toContain("/embed/Ab3_-Ab3_-3");
  });

  it("falls back to a plain card when the video has no title", async () => {
    stubMeta(null);
    render(<Markdown text="Tomorrow: https://www.youtube.com/watch?v=Ab3_-Ab3_-4" />);
    await waitFor(() => expect(screen.getByText("YouTube video")).toBeTruthy());
    expect(screen.getByText("youtu.be/Ab3_-Ab3_-4")).toBeTruthy();
  });

  it("cards a video once per message, and never one quoted as code", () => {
    stubMeta(null);
    const { container } = render(
      <Markdown
        text={
          "See https://youtu.be/Ab3_-Ab3_-5\n\nAgain [it](https://youtu.be/Ab3_-Ab3_-5)\n\n`https://youtu.be/Ab3_-Ab3_-6`"
        }
      />,
    );
    expect(container.querySelectorAll(".md-yt")).toHaveLength(1);
  });

  it("asks again after an outage", async () => {
    const fetchMock = vi.fn(async () => new Response("{}", { status: 503 }));
    vi.stubGlobal("fetch", fetchMock);
    const first = render(<Markdown text="https://youtu.be/Ab3_-Ab3_-9" />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    first.unmount();
    render(<Markdown text="https://youtu.be/Ab3_-Ab3_-9" />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
  });

  it("asks nothing of the owner routes when lookups are off (a share page)", () => {
    const fetchMock = stubMeta("x");
    setYouTubeLookups(false);
    const { container } = render(<Markdown text="https://youtu.be/Ab3_-Ab3_-7" />);
    expect(container.querySelector(".md-yt img")).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Play YouTube video" })).toBeTruthy();
  });

  it("cards nothing on a surface whose text the owner doesn't trust", () => {
    stubMeta(null);
    const { container } = render(
      <LinkHostContext.Provider value={true}>
        <Markdown text="https://youtu.be/Ab3_-Ab3_-8" />
      </LinkHostContext.Provider>,
    );
    expect(container.querySelector(".md-yt")).toBeNull();
    expect(container.querySelector("button.md-link-short")).not.toBeNull();
  });
});

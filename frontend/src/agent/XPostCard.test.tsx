import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { setLinkCardLookups } from "../api/client";
import { embedHeight } from "./XPostCard";
import { LinkHostContext, Markdown } from "./markdown";
import { unmarkXEmbeds, xEmbeds, xPostId } from "./xpost";

afterEach(() => {
  vi.unstubAllGlobals();
  setLinkCardLookups(true);
});

const POST = "https://x.com/BashaReport/status/1870000000000000001";

function stubMeta(found: boolean) {
  const fetchMock = vi.fn(async () =>
    found
      ? new Response(
          JSON.stringify({
            author: "Basha",
            handle: "BashaReport",
            text: "Footage over Iraq",
            media: true,
          }),
          { status: 200 },
        )
      : new Response("{}", { status: 404 }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("spotting X posts", () => {
  it("reads a status link's id and nothing else", () => {
    expect(xPostId(POST)).toBe("1870000000000000001");
    expect(xPostId("https://twitter.com/i/web/status/20")).toBe("20");
    expect(xPostId("https://mobile.x.com/a/status/20/video/1")).toBe("20");
    expect(xPostId("https://x.com/BashaReport")).toBeNull();
    expect(xPostId("https://x.com.evil.example/a/status/20")).toBeNull();
    expect(xPostId("https://x.com/a/status/020")).toBeNull();
  });

  it("only an embed mark asks for a card, and a quoted one is left alone", () => {
    const text = `[link](${POST}) ![show](https://x.com/a/status/20) \`![code](https://x.com/a/status/21)\` ![pic](https://example.com/a.png)`;
    expect(xEmbeds(text)).toEqual([{ id: "20", url: "https://x.com/a/status/20" }]);
    expect(unmarkXEmbeds(text)).toBe(
      `[link](${POST}) [show](https://x.com/a/status/20) \`![code](https://x.com/a/status/21)\` ![pic](https://example.com/a.png)`,
    );
  });

  it("keeps a glued exclamation as punctuation and gives an empty label the address", () => {
    expect(xEmbeds("Look at this![clip](https://x.com/a/status/20)")).toEqual([]);
    expect(unmarkXEmbeds("![](https://x.com/a/status/20)")).toBe(
      "[https://x.com/a/status/20](https://x.com/a/status/20)",
    );
    expect(xEmbeds("(![clip](https://x.com/a/status/20))")).toHaveLength(1);
  });

  it("reads X's resize message and nothing else", () => {
    const msg = { "twttr.embed": { method: "twttr.private.resize", params: [{ height: 611.4 }] } };
    expect(embedHeight(msg)).toBe(612);
    expect(embedHeight(JSON.stringify(msg))).toBe(612);
    expect(embedHeight({ "twttr.embed": { method: "other", params: [{ height: 5 }] } })).toBeNull();
    expect(embedHeight("not json")).toBeNull();
    const huge = { "twttr.embed": { method: "twttr.private.resize", params: [{ height: 1e9 }] } };
    expect(embedHeight(huge)).toBe(2000);
  });
});

describe("X post cards", () => {
  it("leaves a plain X link as a link, with no card and no lookup", () => {
    const fetchMock = stubMeta(true);
    const { container } = render(<Markdown text={`The clip: [@BashaReport on X](${POST})`} />);
    expect(container.querySelector(".md-xp")).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("cards a marked post from the on-box lookup and loads X only on a tap", async () => {
    const fetchMock = stubMeta(true);
    const { container } = render(<Markdown text={`The clip: ![@BashaReport on X](${POST})`} />);
    // The mark is dropped: the prose shows the ordinary link, not a stray "!".
    expect(container.textContent).not.toContain("!");
    expect(container.querySelector(".md-xp")).not.toBeNull();
    expect(await screen.findByText("Footage over Iraq")).toBeTruthy();
    expect(screen.getByText("@BashaReport")).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith("/api/agent/x/1870000000000000001", expect.anything());
    expect(container.querySelector("iframe")).toBeNull();
    act(() => {
      fireEvent.click(screen.getByRole("button", { name: "Show @BashaReport's post" }));
    });
    const src = new URL((container.querySelector("iframe") as HTMLIFrameElement).src);
    expect(src.origin).toBe("https://platform.twitter.com");
    expect(src.pathname).toBe("/embed/Tweet.html");
    expect(src.searchParams.get("id")).toBe("1870000000000000001");
    expect(src.searchParams.get("dnt")).toBe("true");
  });

  it("falls back to a plain card, and plays one thing at a time with YouTube", async () => {
    stubMeta(false);
    const { container } = render(
      <Markdown
        text={"![post](https://x.com/gone/status/99)\n\nAnd https://youtu.be/Ab3_-Ab3_-2"}
      />,
    );
    await waitFor(() => expect(screen.getByText("Post on X")).toBeTruthy());
    act(() => {
      fireEvent.click(screen.getByRole("button", { name: "Show the post on X" }));
    });
    expect(container.querySelector(".md-xp iframe")).not.toBeNull();
    act(() => {
      fireEvent.click(screen.getByRole("button", { name: /^Play / }));
    });
    expect(container.querySelector(".md-xp iframe")).toBeNull();
    expect(container.querySelector(".md-yt iframe")).not.toBeNull();
  });

  it("asks nothing of the owner routes on a share page, and cards nothing untrusted", () => {
    const fetchMock = stubMeta(true);
    setLinkCardLookups(false);
    render(<Markdown text={`![post](${POST})`} />);
    expect(fetchMock).not.toHaveBeenCalled();
    const { container } = render(
      <LinkHostContext.Provider value={true}>
        <Markdown text={`![post](${POST})`} />
      </LinkHostContext.Provider>,
    );
    expect(container.querySelector(".md-xp")).toBeNull();
  });
});

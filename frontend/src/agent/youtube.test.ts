import { describe, expect, it } from "vitest";
import { trimUrl, youtubeRef, youtubeRefs } from "./youtube";

describe("youtubeRef", () => {
  it("reads every single-video URL shape", () => {
    for (const url of [
      "https://www.youtube.com/watch?v=HP8cnsgYsn8",
      "https://youtube.com/watch?feature=share&v=HP8cnsgYsn8",
      "https://m.youtube.com/watch?v=HP8cnsgYsn8",
      "https://youtu.be/HP8cnsgYsn8",
      "https://youtu.be/HP8cnsgYsn8?si=abc",
      "https://www.youtube.com/shorts/HP8cnsgYsn8",
      "https://www.youtube.com/live/HP8cnsgYsn8?feature=shared",
      "https://www.youtube-nocookie.com/embed/HP8cnsgYsn8",
      "http://www.youtube.com/watch?v=HP8cnsgYsn8",
    ]) {
      expect(youtubeRef(url), url).toEqual({ id: "HP8cnsgYsn8" });
    }
  });

  it("keeps a start time in either of YouTube's spellings", () => {
    expect(youtubeRef("https://youtu.be/HP8cnsgYsn8?t=90")).toEqual({
      id: "HP8cnsgYsn8",
      start: 90,
    });
    expect(youtubeRef("https://www.youtube.com/watch?v=HP8cnsgYsn8&t=1h2m3s")).toEqual({
      id: "HP8cnsgYsn8",
      start: 3723,
    });
    expect(youtubeRef("https://youtu.be/HP8cnsgYsn8?t=junk")).toEqual({ id: "HP8cnsgYsn8" });
  });

  it("refuses what isn't one video", () => {
    for (const url of [
      "https://www.youtube.com/@NASASpaceflight",
      "https://www.youtube.com/playlist?list=PL123",
      "https://www.youtube.com/watch?v=short",
      "https://www.youtube.com/watch?v=HP8cnsgYsn8x",
      "https://youtube.com.evil.example/watch?v=HP8cnsgYsn8",
      "https://evil.example/youtu.be/HP8cnsgYsn8",
      "javascript:alert(1)//youtu.be/HP8cnsgYsn8",
      "not a url",
    ]) {
      expect(youtubeRef(url), url).toBeNull();
    }
  });
});

describe("trimUrl", () => {
  it("gives back sentence punctuation and an unopened bracket", () => {
    expect(trimUrl("https://x.com/a.")).toBe("https://x.com/a");
    expect(trimUrl("https://x.com/a),")).toBe("https://x.com/a");
    expect(trimUrl("https://en.wikipedia.org/wiki/Foo_(bar)")).toBe(
      "https://en.wikipedia.org/wiki/Foo_(bar)",
    );
    expect(trimUrl("https://x.com/a.)")).toBe("https://x.com/a");
    expect(trimUrl("https://en.wikipedia.org/wiki/Foo_(bar))")).toBe(
      "https://en.wikipedia.org/wiki/Foo_(bar)",
    );
  });
});

describe("youtubeRefs", () => {
  it("finds bare and markdown links once each, and skips code", () => {
    const text =
      "Watch https://www.youtube.com/watch?v=HP8cnsgYsn8. Or [the simulcast](https://youtu.be/Bl1tKGZzPvk)," +
      " again https://youtu.be/HP8cnsgYsn8 and not `https://youtu.be/C0QiKXg-zwU`.";
    expect(youtubeRefs(text).map((v) => v.id)).toEqual(["HP8cnsgYsn8", "Bl1tKGZzPvk"]);
  });
});

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { LinkHostContext, Markdown, harmonyToFootnotes, markSpots } from "./markdown";

function html(text: string): string {
  return render(<Markdown text={text} />).container.innerHTML;
}

describe("Markdown", () => {
  it("renders inline bold, italic, and code", () => {
    const out = html("a **bold** and *soft* and `x = 1`");
    expect(out).toContain("<strong>bold</strong>");
    expect(out).toContain("<em>soft</em>");
    expect(out).toContain('<code class="md-code">x = 1</code>');
  });

  it("renders an italic span inside bold, with no stray asterisks", () => {
    const out = html("they **cannot write 1,000 *random* numbers** at all");
    expect(out).toContain("<strong>cannot write 1,000 <em>random</em> numbers</strong>");
    expect(out).not.toContain("*");
  });

  it("renders bold that ends on its italic span", () => {
    const out = html("they **cannot write *random***, it seems");
    expect(out).toContain("<strong>cannot write <em>random</em></strong>");
    expect(out).not.toContain("*");
  });

  it("still ends bold at its first close when two bold spans share a line", () => {
    const out = html("**a** and *b* and **c**");
    expect(out).toContain("<strong>a</strong>");
    expect(out).toContain("<em>b</em>");
    expect(out).toContain("<strong>c</strong>");
  });

  it("renders a safe link and drops an unsafe scheme to text", () => {
    const { container } = render(<Markdown text="see [docs](https://example.com)" />);
    const short = container.querySelector(".md-link-short") as HTMLElement;
    expect(short.textContent).toBe("docs");
    // Not link-blue: the collapsed form takes the prose's color, so it carries no `.md-link`.
    expect(short.classList.contains("md-link")).toBe(false);
    expect(document.querySelector("a")).toBeNull();
    fireEvent.click(short);
    const pop = document.querySelector(".md-linkpop") as HTMLElement;
    expect(pop.getAttribute("role")).toBe("dialog");
    expect(pop.querySelector(".md-linkpop-host")?.textContent).toBe("example.com");
    expect(pop.querySelector(".md-linkpop-label")?.textContent).toBe("docs");
    expect(pop.querySelector(".md-linkpop-url")?.textContent).toBe("https://example.com");
    const a = pop.querySelector("a.md-linkpop-go") as HTMLAnchorElement;
    expect(a.getAttribute("href")).toBe("https://example.com");
    expect(a.getAttribute("target")).toBe("_blank");
    expect(a.getAttribute("rel")).toBe("noreferrer noopener");
    const unsafe = html("[click](javascript:alert(1))");
    expect(unsafe).not.toContain("<a");
    expect(unsafe).not.toContain("md-link-short");
    expect(unsafe).toContain("click");
  });

  it("opens a popover with a bare URL's whole address, whose Open is the only link", () => {
    const url = "https://www.space.com/news/live/spacex-starship-flight-16";
    const { container } = render(<Markdown text={`Coverage: ${url}. Then (see https://x.com).`} />);
    const shorts = container.querySelectorAll(".md-link-short");
    expect([...shorts].map((b) => b.textContent)).toEqual(["space.com/…", "x.com"]);
    expect(shorts[0]?.getAttribute("title")).toBe(url);
    // Nothing navigates until the owner has seen where it goes.
    expect(document.querySelector("a")).toBeNull();
    // The punctuation after each URL stays prose.
    expect(container.textContent).toContain("space.com/…. Then (see x.com).");
    expect(container.querySelector("time")).toBeNull();
    fireEvent.click(shorts[0] as HTMLElement);
    expect(shorts[0]?.getAttribute("aria-expanded")).toBe("true");
    const pops = document.querySelectorAll(".md-linkpop");
    expect(pops).toHaveLength(1);
    // The whole address, never trimmed.
    expect(pops[0]?.querySelector(".md-linkpop-url")?.textContent).toBe(url);
    const a = pops[0]?.querySelector("a.md-linkpop-go") as HTMLAnchorElement;
    expect(a.getAttribute("href")).toBe(url);
    // Focus moves onto Open, so a keyboard user lands where the next step is.
    expect(document.activeElement).toBe(a);
    // The short form stays in the prose; a second tap on it folds the popover.
    expect(container.querySelectorAll(".md-link-short")).toHaveLength(2);
    fireEvent.click(shorts[0] as HTMLElement);
    expect(document.querySelector(".md-linkpop")).toBeNull();
  });

  it("closes the popover on a tap elsewhere or Escape, handing focus back on Escape", () => {
    const { container } = render(<Markdown text="see https://example.com/a and more" />);
    const short = container.querySelector(".md-link-short") as HTMLElement;
    fireEvent.click(short);
    // A tap inside the popover keeps it.
    fireEvent.pointerDown(document.querySelector(".md-linkpop-url") as HTMLElement);
    expect(document.querySelector(".md-linkpop")).not.toBeNull();
    fireEvent.pointerDown(document.body);
    expect(document.querySelector(".md-linkpop")).toBeNull();
    fireEvent.click(short);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(document.querySelector(".md-linkpop")).toBeNull();
    expect(document.activeElement).toBe(short);
  });

  it("keeps the popover with its link through a scroll, closing it only once the link is gone", () => {
    const { container } = render(<Markdown text="see https://example.com/a and more" />);
    const short = container.querySelector(".md-link-short") as HTMLElement;
    const rect = (top: number) =>
      ({ top, bottom: top + 20, left: 10, right: 110, width: 100, height: 20 }) as DOMRect;
    short.getBoundingClientRect = () => rect(100);
    fireEvent.click(short);
    // A reply streaming in scrolls the chat: the box follows its link.
    short.getBoundingClientRect = () => rect(60);
    fireEvent.scroll(document);
    const pop = document.querySelector(".md-linkpop") as HTMLElement;
    expect(pop.style.top).toBe("88px");
    short.getBoundingClientRect = () => rect(-200);
    fireEvent.scroll(document);
    expect(document.querySelector(".md-linkpop")).toBeNull();
  });

  it("never lets the popover run past the room it has", () => {
    const { container } = render(<Markdown text="see https://example.com/a" />);
    const short = container.querySelector(".md-link-short") as HTMLElement;
    const h = window.innerHeight;
    // Near the bottom of the screen: it opens upward, held to the room above.
    short.getBoundingClientRect = () =>
      ({ top: h - 40, bottom: h - 20, left: 10, right: 110, width: 100, height: 20 }) as DOMRect;
    fireEvent.click(short);
    const pop = document.querySelector(".md-linkpop") as HTMLElement;
    expect(pop.style.top).toBe("");
    expect(pop.style.maxHeight).toBe(`${h - 40 - 8 - 12}px`);
  });

  it("copies the whole address from the popover", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const { container } = render(<Markdown text="see https://example.com/a/b?c=1" />);
    fireEvent.click(container.querySelector(".md-link-short") as HTMLElement);
    const copyBtn = screen.getByRole("button", { name: "Copy" });
    // An icon beside the word, like Open's.
    expect(copyBtn.querySelector("svg")).not.toBeNull();
    fireEvent.click(copyBtn);
    expect(writeText).toHaveBeenCalledWith("https://example.com/a/b?c=1");
    expect(await screen.findByRole("button", { name: "Copied" })).toBeTruthy();
  });

  it("opens a link inside a toggle without toggling it, and by keyboard", () => {
    const toggle = vi.fn();
    const { container } = render(
      // biome-ignore lint/a11y/useKeyWithClickEvents: a stand-in for a plan task's head
      <div onClick={toggle}>
        <Markdown text="task: http://10.0.0.5:8080/x" />
      </div>,
    );
    const short = container.querySelector(".md-link-short") as HTMLElement;
    expect(short.textContent).toBe("10.0.0.5:8080/…");
    expect(short.getAttribute("role")).toBe("button");
    fireEvent.keyDown(short, { key: "Enter" });
    const go = document.querySelector("a.md-linkpop-go") as HTMLAnchorElement;
    expect(go.getAttribute("href")).toBe("http://10.0.0.5:8080/x");
    fireEvent.click(go);
    expect(toggle).not.toHaveBeenCalled();
  });

  it("keeps a citation or calc marker glued onto a bare URL", () => {
    const { container } = render(
      <Markdown text="See https://example.com/page[^1] and https://example.com.[^2] then (https://x.com)[^3]." />,
    );
    const titles = [...container.querySelectorAll(".md-link-short")].map((b) =>
      b.getAttribute("title"),
    );
    expect(titles).toEqual(["https://example.com/page", "https://example.com", "https://x.com"]);
    expect(container.innerHTML.match(/class="md-cite"/g)).toHaveLength(3);
  });

  it("names a bare URL's host on an untrusted surface", () => {
    const { container } = render(
      <LinkHostContext.Provider value={true}>
        <Markdown text="go https://my-box@evil.example/x" />
      </LinkHostContext.Provider>,
    );
    expect(container.querySelector(".md-link-short")?.textContent).toBe("evil.example/…");
    expect(container.querySelector(".md-link-host")?.textContent).toBe("evil.example");
  });

  it("never links a non-web scheme, whatever its case or padding", () => {
    for (const bad of ["JAVASCRIPT:alert(1)", " javascript:alert(1)", "data:text/html,x"]) {
      const out = html(`[click](${bad})`);
      expect(out).not.toContain("<a");
      expect(out).toContain("click");
    }
  });

  it("keeps a web citation whose URL has an unsafe scheme as a plain numbered chip", () => {
    const { container } = render(
      <Markdown
        text="claim.[^1]"
        cites={[{ kind: "web", url: "javascript:alert(1)", title: "x" }]}
      />,
    );
    expect(container.querySelector("a")).toBeNull();
    expect(container.querySelector(".md-webcite")).toBeNull();
    expect(container.querySelector(".md-cite button")?.textContent).toBe("1");
  });

  it("renders headings, lists, blockquotes, and code blocks", () => {
    const out = html(
      "# Title\n\n- one\n- two\n\n1. first\n2. second\n\n> a quote\n\n```\ncode line\n```",
    );
    expect(out).toMatch(/<h3 class="md-h">Title<\/h3>/);
    expect(out).toContain('<ul class="md-ul">');
    expect((out.match(/<li>/g) ?? []).length).toBe(4);
    expect(out).toContain('<ol class="md-ol">');
    expect(out).toContain('<blockquote class="md-quote">a quote</blockquote>');
    expect(out).toContain('<pre class="md-pre"><code>code line</code></pre>');
  });

  it("keeps a blank-line-separated ordered list as one auto-numbered list", () => {
    // The model double-spaces its items AND restarts every marker at "1." — the old
    // parser split this into three single-item <ol>s, each rendering "1." (the reported
    // "1. 1. 1." bug). It must now be ONE <ol> so the browser numbers 1, 2, 3.
    const out = html('1. "First video"\n\n1. "Second video"\n\n1. "Third video"');
    expect((out.match(/<ol[ >]/g) ?? []).length).toBe(1);
    expect((out.match(/<li>/g) ?? []).length).toBe(3);
    // start=1 is the default, so no explicit start attribute clutters the markup.
    expect(out).toContain('<ol class="md-ol">');
    expect(out).toContain("First video");
    expect(out).toContain("Third video");
  });

  it("keeps a blank-line-separated bullet list as one list", () => {
    const out = html("- one\n\n- two\n\n- three");
    expect((out.match(/<ul[ >]/g) ?? []).length).toBe(1);
    expect((out.match(/<li>/g) ?? []).length).toBe(3);
  });

  it("honors an ordered list that starts at a non-1 number", () => {
    const out = html("3. third\n4. fourth");
    expect(out).toContain('<ol class="md-ol" start="3">');
    expect((out.match(/<li>/g) ?? []).length).toBe(2);
  });

  it("splits two ordered lists separated by prose into distinct lists", () => {
    // A paragraph between the lists ends the first — they must NOT merge across it.
    const out = html("1. a\n2. b\n\nSome prose.\n\n1. c\n2. d");
    expect((out.match(/<ol[ >]/g) ?? []).length).toBe(2);
    expect(out).toContain('<p class="md-p">Some prose.</p>');
    expect((out.match(/<li>/g) ?? []).length).toBe(4);
  });

  it("renders a GFM pipe table as a real table grid", () => {
    const out = html(
      "| Time | Temp | Notes |\n|------|------|-------|\n| 6 PM | 93 | Strongest rain |\n| 8 PM | 87 | Easing |",
    );
    expect(out).toContain('<table class="md-table">');
    // Header cells live in a thead, body rows in a tbody.
    expect(out).toContain("<thead>");
    expect((out.match(/<th[ >]/g) ?? []).length).toBe(3);
    expect((out.match(/<tbody>/g) ?? []).length).toBe(1);
    expect((out.match(/<tr>/g) ?? []).length).toBe(3); // 1 header + 2 body
    expect((out.match(/<td[ >]/g) ?? []).length).toBe(6); // 2 rows × 3 cols
    expect(out).toContain("Strongest rain");
    // The pipes are gone — no raw "| 6 PM |" leaking into prose.
    expect(out).not.toContain("| 6 PM |");
  });

  it("parses tables without outer border pipes and applies column alignment", () => {
    const out = html("a | b | c\n:--- | :--: | ---:\n1 | 2 | 3");
    expect(out).toContain('<table class="md-table">');
    expect(out).toContain("text-align: center");
    expect(out).toContain("text-align: right");
  });

  it("pads short rows and drops overflow to the header's column count", () => {
    const out = html("| A | B | C |\n|---|---|---|\n| only-one |\n| w | x | y | z |");
    // Every body row renders exactly three cells regardless of how many it supplied.
    expect((out.match(/<td[ >]/g) ?? []).length).toBe(6);
    expect(out).toContain("only-one");
    expect(out).not.toContain("z"); // the 4th cell of the over-long row is dropped
  });

  it("scans inline markup and entities inside table cells", () => {
    const onEntity = vi.fn();
    render(
      <Markdown
        text={"| Who | Note |\n|-----|------|\n| Odette | **busy** |"}
        onEntity={onEntity}
        entities={[{ entity_id: "e2", label: "Odette", domain: "health" }]}
      />,
    );
    expect(document.querySelector(".md-table")).not.toBeNull();
    expect(document.querySelector("td strong")?.textContent).toBe("busy");
    fireEvent.click(screen.getByRole("button", { name: "Odette" }));
    expect(onEntity).toHaveBeenCalledWith("e2");
  });

  it("starts a table even when prose precedes it with no blank line", () => {
    const out = html("Here is the forecast:\n| Time | Temp |\n|------|------|\n| 6 PM | 93 |");
    expect(out).toContain('<table class="md-table">');
    expect(out).toContain("Here is the forecast:");
  });

  it("renders <br> in a table cell as a real line break, not literal text", () => {
    // A GFM cell can't hold a literal newline, so models emit <br> to break lines
    // inside one — it must become a real <br>, not the leaked text "<br>".
    const out = html("| Item | Details |\n|------|------|\n| Flour | 2 cups<br>5 tsp powder |");
    expect(out).toContain("<td>Flour</td>");
    expect(out).toContain("2 cups<br>5 tsp powder");
    expect(out).not.toContain("&lt;br&gt;");
  });

  it("honors <br/> and <br /> variants, any case", () => {
    expect(html("a<br/>b")).toContain("a<br>b");
    expect(html("a<br />b")).toContain("a<br>b");
    expect(html("a<BR>b")).toContain("a<br>b");
  });

  it("does not treat a horizontal-rule-like line as a table", () => {
    // A pipe-free line followed by dashes is not a table (no header pipe).
    const out = html("just prose\n---\nmore prose");
    expect(out).not.toContain("<table");
  });

  it("splits paragraphs and keeps soft breaks within one", () => {
    const out = html("line a\nline b\n\nsecond para");
    expect((out.match(/<p class="md-p">/g) ?? []).length).toBe(2);
    expect(out).toContain("<br>");
  });

  it("marks explicit dates as temporal chips with a normalized title", () => {
    const iso = html("born on 2026-03-19 sharp");
    expect(iso).toMatch(/<time class="md-temporal"[^>]*>2026-03-19<\/time>/);
    // ISO dates are read as a calendar day (UTC) so the weekday is stable.
    expect(iso).toContain('title="Thursday, March 19, 2026"');

    expect(html("met her March 19, 1986 at noon")).toMatch(
      /<time class="md-temporal"[^>]*>March 19, 1986<\/time>/,
    );
  });

  it("does not mangle unclosed emphasis or stray asterisks", () => {
    expect(html("a **bold start with no end")).not.toContain("<strong>");
    expect(html("3 * 4 * 5 = 60")).not.toContain("<em>");
  });

  it("renders an unclosed code fence as a code block to the end", () => {
    expect(html("```\nstuck open")).toContain('<pre class="md-pre"><code>stuck open</code></pre>');
  });

  it("renders [^n] as a tappable citation that calls onCite with the number", () => {
    const onCite = vi.fn();
    render(<Markdown text="You were born then.[^1] More.[^2]" onCite={onCite} />);
    fireEvent.click(screen.getByRole("button", { name: "2" }));
    expect(onCite).toHaveBeenCalledWith(2);
  });

  it("strips a browsing model's 【N†…】 citations, keeping the prose clean", () => {
    // gpt-oss emits fullwidth-bracket citations with a † dagger; they point at its
    // own browse state and can't map to our chips, so they're removed (with the one
    // leading space) rather than leaked as raw text.
    const out = html("about 18 hours 27 minutes 【13†L9-L13】 under typical traffic.");
    expect(out).toContain("18 hours 27 minutes under typical traffic.");
    expect(out).not.toContain("†");
    expect(out).not.toContain("13");
  });

  it("strips the ASCII [N†…] citation form and multiple in a row", () => {
    const out = html("The drive is long [13†L9-L13][14†L1-L5] today.");
    expect(out).toContain("The drive is long today.");
    expect(out).not.toContain("†");
  });

  it("linkifies a browsing model's bare-URL citation 【https://…】 (no dagger)", () => {
    // gpt-oss sometimes wraps a real source URL in its fullwidth citation brackets
    // with no dagger — unlike the 【N†…】 cursor form, this points at a followable
    // page, so it becomes a tappable link (brackets dropped) rather than leaking.
    const { container } = render(
      <Markdown text="contact page: 【https://www.coghillfarm.com/contact】 for details." />,
    );
    const short = container.querySelector(".md-link-short") as HTMLElement;
    expect(short.textContent).toBe("coghillfarm.com/…");
    fireEvent.click(short);
    expect(document.querySelector("a.md-linkpop-go")?.getAttribute("href")).toBe(
      "https://www.coghillfarm.com/contact",
    );
    // The fullwidth brackets are consumed — not leaked into the prose.
    expect(document.body.textContent).not.toContain("【");
    expect(document.body.textContent).not.toContain("】");
    // The surrounding prose still flows around the link.
    expect(document.body.textContent).toContain("contact page:");
    expect(document.body.textContent).toContain("for details.");
  });

  it("still strips the 【N†…】 cursor citation and never linkifies it", () => {
    // The dagger form must keep its existing strip behavior even now that a sibling
    // bare-URL form linkifies — a cursor citation is not a followable link.
    const out = html("about 18 hours 【13†L9-L13】 away.");
    expect(out).not.toContain("<a");
    expect(out).not.toContain("†");
    expect(out).not.toContain("【");
  });

  it("harmonyToFootnotes rewrites gpt-oss harmony citations to [^n], superscripts and all", () => {
    // A deep-research synthesizer on gpt-oss cites the numbered SOURCES list in its own
    // harmony notation — fullwidth brackets, a † dagger, and the number in Unicode
    // superscripts — instead of [^n]. The number IS the source index, so fold it back.
    expect(harmonyToFootnotes("~62 GB 【410†L1-L8】.")).toBe("~62 GB [^410].");
    expect(harmonyToFootnotes("~62 GB 【⁴¹⁰†L1-L8】.")).toBe("~62 GB [^410].");
    expect(harmonyToFootnotes("drop [13†L9-L13] vs.")).toBe("drop [^13] vs.");
    // A real [^n] the model already produced is left alone.
    expect(harmonyToFootnotes("already cited [^7].")).toBe("already cited [^7].");
  });

  it("renders a harmony 【N†…】 citation as a favicon chip when harmonyCitations is on", () => {
    // The deep-research report opts in: gpt-oss's 【410†L1-L8】 maps to web_sources[409],
    // so it must become the same tappable favicon a [^n] does — not get stripped.
    const cites = Array.from({ length: 410 }, () => ({ kind: "note" as const, noteId: "x" }));
    cites[409] = {
      kind: "web",
      url: "https://huggingface.co/google/gemma-4-31b",
      title: "Gemma 4",
    } as never;
    const { container } = render(
      <Markdown text="~62 GB BF16 【⁴¹⁰†L1-L8】 dense." cites={cites} harmonyCitations />,
    );
    const img = container.querySelector(".md-webcite img.md-favicon") as HTMLImageElement;
    expect(img?.getAttribute("src")).toBe("/api/agent/favicon?host=huggingface.co");
    expect(container.querySelector(".md-webcite .md-cite-n")?.textContent).toBe("410");
    expect(document.body.textContent).not.toContain("†");
  });

  it("leaves harmony citations stripped by default (opt-in only, browse turns unchanged)", () => {
    // Without harmonyCitations, a 【N†…】 is still browse noise and is stripped — a normal
    // agent turn must not start rendering the model's private cursor as a citation.
    const { container } = render(
      <Markdown
        text="~62 GB 【410†L1-L8】 dense."
        cites={[{ kind: "web", url: "https://example.com", title: "x" }]}
      />,
    );
    expect(container.querySelector(".md-webcite")).toBeNull();
    expect(document.body.textContent).not.toContain("†");
    expect(document.body.textContent).not.toContain("410");
  });

  it("renders [^n] as a favicon + number pill whose tap opens the Open/Copy box", () => {
    // jerv cites a web claim with [^n]; the target resolves to the source URL, so the
    // marker becomes a combined pill (favicon served on-box, never by the host) with the
    // footnote number alongside. Like a short link, the first tap only opens the box.
    const { container } = render(
      <Markdown
        text="Bluey: The Videogame released in 2023.[^1]"
        cites={[{ kind: "web", url: "https://www.xbox.com/games/store/bluey/9N2", title: "Xbox" }]}
      />,
    );
    const pill = container.querySelector(".md-webcite .md-webcite-btn") as HTMLElement;
    expect(container.querySelector(".md-webcite a")).toBeNull();
    const img = pill.querySelector("img.md-favicon") as HTMLImageElement;
    expect(img?.getAttribute("src")).toBe("/api/agent/favicon?host=www.xbox.com");
    expect(pill.querySelector(".md-cite-n")?.textContent).toBe("1");
    expect(pill.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(pill);
    expect(pill.getAttribute("aria-expanded")).toBe("true");
    expect(pill.classList.contains("md-webcite-btn-on")).toBe(true);
    const pop = document.querySelector(".md-linkpop") as HTMLElement;
    expect(pop.querySelector(".md-linkpop-host")?.textContent).toBe("xbox.com");
    expect(pop.querySelector(".md-linkpop-label")?.textContent).toBe("Xbox");
    expect(pop.querySelector(".md-linkpop-url")?.textContent).toBe(
      "https://www.xbox.com/games/store/bluey/9N2",
    );
    const go = pop.querySelector("a.md-linkpop-go") as HTMLAnchorElement;
    expect(go.getAttribute("href")).toBe("https://www.xbox.com/games/store/bluey/9N2");
    expect(go.getAttribute("target")).toBe("_blank");
    fireEvent.click(pill);
    expect(document.querySelector(".md-linkpop")).toBeNull();
  });

  it("opens a web pill's box from the keyboard and names the source", () => {
    const { container } = render(
      <Markdown
        text="Claim.[^1]"
        cites={[{ kind: "web", url: "https://example.org/a", title: "Ex" }]}
      />,
    );
    const pill = container.querySelector(".md-webcite-btn") as HTMLElement;
    expect(pill.getAttribute("aria-label")).toBe("Source: Ex");
    expect(pill.getAttribute("title")).toBe("Ex");
    fireEvent.keyDown(pill, { key: "Enter" });
    expect(document.querySelector(".md-linkpop")).not.toBeNull();
  });

  it("marks a page cited without being read in full, and says so in its box", () => {
    const { container } = render(
      <Markdown
        text="Read.[^1] Snippet.[^2]"
        cites={[
          { kind: "web", url: "https://example.org/a", title: "Read" },
          { kind: "web", url: "https://example.org/b", title: "Hit", unopened: true },
        ]}
      />,
    );
    const [read, hit] = [...container.querySelectorAll(".md-webcite")];
    expect(read?.classList.contains("md-webcite-unopened")).toBe(false);
    expect(hit?.classList.contains("md-webcite-unopened")).toBe(true);
    const btn = hit?.querySelector(".md-webcite-btn") as HTMLElement;
    expect(btn.getAttribute("aria-label")).toBe("Source: Not read in full · Hit");
    fireEvent.click(btn);
    const pop = document.querySelector(".md-linkpop") as HTMLElement;
    expect(pop.querySelector(".md-linkpop-label")?.textContent).toBe("Not read in full · Hit");
  });

  it("keeps the chip when a marker carries words after its number", () => {
    const { container } = render(
      <Markdown
        text="Denied it.[^2 source list] Next."
        cites={[
          { kind: "web", url: "https://example.org/a", title: "A" },
          { kind: "web", url: "https://example.org/b", title: "B" },
        ]}
      />,
    );
    expect(container.textContent).not.toContain("source list");
    const pill = container.querySelector(".md-webcite-btn") as HTMLElement;
    expect(pill.getAttribute("aria-label")).toBe("Source: B");
  });

  it("leaves a web pill with no title without a label line in its box", () => {
    const { container } = render(
      <Markdown
        text="Claim.[^1]"
        cites={[{ kind: "web", url: "https://example.org/a", title: "" }]}
      />,
    );
    fireEvent.click(container.querySelector(".md-webcite-btn") as HTMLElement);
    const pop = document.querySelector(".md-linkpop") as HTMLElement;
    expect(pop.querySelector(".md-linkpop-label")).toBeNull();
    expect(pop.querySelector(".md-linkpop-url")?.textContent).toBe("https://example.org/a");
  });

  it("keeps the numbered chip (onCite) when the cite target is a note", () => {
    const onCite = vi.fn();
    render(
      <Markdown
        text="From your note.[^1]"
        onCite={onCite}
        cites={[{ kind: "note", noteId: "note-7" }]}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "1" }));
    expect(onCite).toHaveBeenCalledWith(1);
  });

  it("strips a browsing model's 【source: …】 prose citation (no URL, not tappable)", () => {
    // The old leak: a narrated source with no followable link. We now ask jerv for
    // [^n] markers, but strip this stray form so it never shows as raw brackets.
    const out = html("Bluey: The Videogame released in 2023 【source: Wikipedia page for Bluey】.");
    expect(out).toContain("Bluey: The Videogame released in 2023.");
    expect(out).not.toContain("【");
    expect(out).not.toContain("source:");
  });

  it("leaves legitimate 【…】 brackets that aren't source citations untouched", () => {
    // The strip is keyed to the "source" keyword, so it never eats fullwidth brackets
    // used for ordinary content (e.g. a CJK heading).
    const out = html("見出し: 【重要】 のお知らせ。");
    expect(out).toContain("【重要】");
  });

  it("does not touch a real [^n] source citation (no dagger)", () => {
    const onCite = vi.fn();
    render(<Markdown text="You were born then.[^1]" onCite={onCite} />);
    fireEvent.click(screen.getByRole("button", { name: "1" }));
    expect(onCite).toHaveBeenCalledWith(1);
  });

  it("renders a fullwidth 【^n】 citation as a tappable chip (a browsing model's form)", () => {
    // gpt-oss sometimes emits 【^1】 instead of [^1]; it must still become a tappable
    // citation, not leak as the raw bracketed token.
    const onCite = vi.fn();
    render(<Markdown text="You were born in 1986 【^1】." onCite={onCite} />);
    const out = document.body.textContent ?? "";
    expect(out).not.toContain("【");
    fireEvent.click(screen.getByRole("button", { name: "1" }));
    expect(onCite).toHaveBeenCalledWith(1);
  });

  it("leaves a fullwidth bracketed non-number (CJK content) as text", () => {
    // Only digit-only fullwidth brackets are citations — 【重要】 stays content.
    const out = html("見出し: 【重要】 のお知らせ。");
    expect(out).toContain("【重要】");
  });

  it("places a Google Maps pin after a US postal address", () => {
    const out = html("The farm's address is P.O. Box 2782, Clanton, Alabama 35046, USA today.");
    const pin = document.querySelector("a.md-place");
    expect(pin).not.toBeNull();
    expect(pin?.getAttribute("aria-label")).toBe("Open in Google Maps");
    const href = pin?.getAttribute("href") ?? "";
    expect(href.startsWith("https://www.google.com/maps/search/?api=1&query=")).toBe(true);
    // The whole address (whitespace-collapsed) is the map query.
    expect(decodeURIComponent(href)).toContain("P.O. Box 2782, Clanton, Alabama 35046, USA");
    // The address text still reads as prose around the pin, and the pin opens
    // externally.
    expect(document.body.textContent).toContain("Clanton, Alabama 35046");
    expect(pin?.getAttribute("target")).toBe("_blank");
    expect(pin?.getAttribute("rel")).toBe("noreferrer noopener");
    expect(out).toContain('class="md-place"');
  });

  it("places a pin from a bare 'City, ST 12345' code form", () => {
    const out = html("Mailing: Clanton, AL 35046.");
    expect(out).toContain('class="md-place"');
    expect(
      decodeURIComponent(document.querySelector("a.md-place")?.getAttribute("href") ?? ""),
    ).toContain("Clanton, AL 35046");
  });

  it("pins a ZIP-less street address anchored by its street suffix", () => {
    // The shape the showtimes answer emitted — a street number + suffix, city, and
    // state code, but no ZIP. The number+suffix pair is enough to pin it.
    const out = html(
      "Now playing at Epic Theatres – Titusville (2505 South Hopkins Ave, Titusville, FL) today.",
    );
    expect(out).toContain('class="md-place"');
    expect(
      decodeURIComponent(document.querySelector("a.md-place")?.getAttribute("href") ?? ""),
    ).toContain("2505 South Hopkins Ave, Titusville, FL");
  });

  it("does not pin a number+comma prose run lacking a street suffix", () => {
    // A leading number and a stray uppercase code, but no street suffix — must not
    // masquerade as an address.
    expect(html("I waited 20 minutes, Tom, IN a hurry to leave.")).not.toContain("md-place");
  });

  it("links a signed decimal GPS pair to its lat,lng query", () => {
    const out = html("HQ is at 40.7128, -74.0060 near the river.");
    const pin = document.querySelector("a.md-place");
    expect(pin).not.toBeNull();
    const href = decodeURIComponent(pin?.getAttribute("href") ?? "");
    expect(href).toContain("query=40.7128,-74.006");
    // The surrounding prose still flows.
    expect(document.body.textContent).toContain("near the river.");
    expect(out).toContain("40.7128, -74.0060");
  });

  it("links a hemisphere GPS pair (N/S, E/W) with correct signs", () => {
    const href = decodeURIComponent(
      render(<Markdown text="Site: 34.0522° N, 118.2437° W." />)
        .container.querySelector("a.md-place")
        ?.getAttribute("href") ?? "",
    );
    // S/W hemispheres become negative; N stays positive.
    expect(href).toContain("query=34.0522,-118.2437");
  });

  it("does not pin a plain decimal list, a price pair, or an out-of-range pair", () => {
    // No minus and no hemisphere — a number list, not a coordinate.
    expect(html("scores were 5.50, 10.25 overall")).not.toContain("md-place");
    // Currency stays untouched.
    expect(html("It costs between $5 and $10 today.")).not.toContain("md-place");
    // A signed pair whose latitude exceeds 90° is rejected.
    expect(html("readings of -95.5, 200.4 logged")).not.toContain("md-place");
  });

  it("does not pin a state name without a ZIP", () => {
    expect(html("She moved to Alabama last spring.")).not.toContain("md-place");
  });

  it("linkifies an entity label in the prose and opens it on tap", () => {
    const onEntity = vi.fn();
    render(
      <Markdown
        text="You are **Jeff Hopkins**, married to Odette."
        onEntity={onEntity}
        entities={[
          { entity_id: "e1", label: "Jeff Hopkins", domain: "general" },
          { entity_id: "e2", label: "Odette", domain: "health" },
          // surfaced but never named in the text — no inline link to make
          { entity_id: "e3", label: "Acme Corp", domain: "general" },
        ]}
      />,
    );
    // The name inside bold is still linked (matching recurses through emphasis).
    fireEvent.click(screen.getByRole("button", { name: "Jeff Hopkins" }));
    expect(onEntity).toHaveBeenCalledWith("e1");
    fireEvent.click(screen.getByRole("button", { name: "Odette" }));
    expect(onEntity).toHaveBeenCalledWith("e2");
    // An entity that isn't mentioned makes no link.
    expect(screen.queryByRole("button", { name: "Acme Corp" })).toBeNull();
  });

  it("links a prose name that is an alias, not the canonical label", () => {
    const onEntity = vi.fn();
    render(
      <Markdown
        text="You are Jeff Hopkins."
        onEntity={onEntity}
        // canonical label "Me" never appears; the alias does and must link.
        entities={[{ entity_id: "me", label: "Me", domain: "general", aliases: ["Jeff Hopkins"] }]}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Jeff Hopkins" }));
    expect(onEntity).toHaveBeenCalledWith("me");
  });

  it("anchors an amber ⚠ flag after an ungrounded claim and reveals its reason on tap", () => {
    const onFlag = vi.fn();
    const { rerender } = render(
      <Markdown
        text="You were born in 1986. The roof needs replacing."
        flags={[{ id: "ug-0", claim: "The roof needs replacing.", reason: "Not in your notes." }]}
        onFlag={onFlag}
      />,
    );
    const flag = screen.getByRole("button", { name: "unverified claim" });
    expect(flag).toHaveClass("md-flag");
    // The note isn't shown until tapped.
    expect(screen.queryByText("Not in your notes.")).toBeNull();
    fireEvent.click(flag);
    expect(onFlag).toHaveBeenCalledWith("ug-0");
    // Drive the open state back in (the surface owns it) — the reason appears.
    rerender(
      <Markdown
        text="You were born in 1986. The roof needs replacing."
        flags={[{ id: "ug-0", claim: "The roof needs replacing.", reason: "Not in your notes." }]}
        onFlag={onFlag}
        openFlag="ug-0"
      />,
    );
    expect(screen.getByText("Not in your notes.")).toBeInTheDocument();
  });

  it("highlights the flagged claim text with .md-claim alongside the ⚠", () => {
    render(
      <Markdown
        text="You were born in 1986. The roof needs replacing."
        flags={[{ id: "ug-0", claim: "The roof needs replacing.", reason: "Not in your notes." }]}
      />,
    );
    const claim = document.querySelector(".md-claim");
    expect(claim).not.toBeNull();
    // The highlight wraps the flagged TEXT verbatim (subtle amber treatment), and
    // the ⚠ flag still sits alongside it.
    expect(claim?.textContent).toBe("The roof needs replacing.");
    expect(screen.getByRole("button", { name: "unverified claim" })).toBeInTheDocument();
    // The grounded prefix sentence is not highlighted.
    expect(document.body.textContent).toContain("You were born in 1986.");
  });

  it("does not highlight any text on a grounded / no-verdict turn", () => {
    render(<Markdown text="You were born in 1986. All grounded here." />);
    expect(document.querySelector(".md-claim")).toBeNull();
  });

  it("gives the end-of-bubble fallback flag no .md-claim highlight", () => {
    render(
      <Markdown
        text="An entirely different answer than the verdict expected."
        flags={[
          { id: "ug-0", claim: "A sentence that is nowhere in the prose.", reason: "no source" },
        ]}
      />,
    );
    // The fallback drops only the ⚠ — no claim text exists to highlight.
    expect(document.querySelector(".md-flag-fallback")).not.toBeNull();
    expect(document.querySelector(".md-claim")).toBeNull();
  });

  it("anchors a flag through inline markdown (a bolded claim still matches)", () => {
    render(
      <Markdown
        text="**The roof needs replacing.**"
        flags={[{ id: "ug-0", claim: "**The roof needs replacing.**", reason: "no source" }]}
      />,
    );
    // The claim's markdown source matches the rendered (marker-stripped) prose.
    expect(screen.getByRole("button", { name: "unverified claim" })).toBeInTheDocument();
    expect(document.querySelector(".md-flag-fallback")).toBeNull();
  });

  it("falls back to an end-of-bubble flag when a claim can't be located in the prose", () => {
    render(
      <Markdown
        text="An entirely different answer than the verdict expected."
        flags={[
          { id: "ug-0", claim: "A sentence that is nowhere in the prose.", reason: "no source" },
        ]}
      />,
    );
    // No inline anchor was possible, so a single end-of-bubble flag stands in.
    const fallback = document.querySelector(".md-flag-fallback");
    expect(fallback).not.toBeNull();
    expect(fallback?.querySelector(".md-flag")).not.toBeNull();
  });

  it("does not flag a grounded sentence that merely repeats an ungrounded claim as a prefix", () => {
    // The same phrasing recurs: once as a standalone ungrounded sentence, then as
    // the PREFIX of a longer grounded sentence. Only the standalone one is flagged —
    // the boundary guard must not inject a false warning into the grounded prose.
    render(
      <Markdown
        text="The roof needs replacing. The roof needs replacing soon and was paid for."
        flags={[{ id: "ug-0", claim: "The roof needs replacing", reason: "no source" }]}
      />,
    );
    expect(screen.getAllByRole("button", { name: "unverified claim" })).toHaveLength(1);
    expect(document.querySelector(".md-flag-fallback")).toBeNull();
    // The grounded second sentence is still present as unflagged prose.
    expect(document.body.textContent).toContain("soon and was paid for");
  });

  it("degrades to the end-of-bubble fallback instead of anchoring a claim mid-sentence", () => {
    // The claim occurs only mid-sentence (not on a sentence boundary), so no inline
    // anchor is valid — it must fall back rather than mis-anchor inside the sentence.
    render(
      <Markdown
        text="We discussed that the roof needs replacing soon, per the contractor."
        flags={[{ id: "ug-0", claim: "the roof needs replacing soon", reason: "no source" }]}
      />,
    );
    expect(document.querySelector(".md-flag-fallback")).not.toBeNull();
    // The only flag is the fallback's — no inline mid-sentence anchor was placed.
    expect(document.querySelectorAll(".md-flag-wrap")).toHaveLength(1);
    expect(document.querySelector(".md-flag-fallback .md-flag-wrap")).not.toBeNull();
  });

  it("renders no flag when there are none (unchanged prose)", () => {
    render(<Markdown text="A perfectly grounded answer." />);
    expect(screen.queryByRole("button", { name: "unverified claim" })).toBeNull();
    expect(document.querySelector(".md-flag-fallback")).toBeNull();
  });

  it("typesets inline $…$ math with KaTeX", () => {
    const out = html("The mass-energy law is $E = mc^2$ in physics.");
    // KaTeX emits its own .katex markup inside our .md-math span.
    expect(out).toContain('class="md-math"');
    expect(out).toContain("katex");
    // The dollar delimiters are consumed (not leaked as literal text).
    expect(document.body.textContent).not.toContain("$E = mc^2$");
    // The surrounding prose still flows around the equation.
    expect(document.body.textContent).toContain("The mass-energy law is");
    expect(document.body.textContent).toContain("in physics.");
  });

  it("typesets inline \\(…\\) math with KaTeX", () => {
    const out = html("Pythagoras: \\(a^2 + b^2 = c^2\\) holds.");
    expect(out).toContain('class="md-math"');
    expect(out).toContain("katex");
    // The \(…\) delimiters are consumed, not shown verbatim.
    expect(document.body.textContent).not.toContain("\\(");
    expect(document.body.textContent).not.toContain("\\)");
  });

  it("renders $$…$$ as a centered display-math block", () => {
    const out = html("The integral:\n\n$$\\int_0^1 x^2 \\, dx = \\tfrac{1}{3}$$\n\ndone.");
    expect(out).toContain('class="md-math-wrap"');
    expect(out).toContain("katex-display");
    expect(document.body.textContent).toContain("done.");
  });

  it("renders \\[…\\] as a display-math block, including multi-line", () => {
    const out = html("\\[\nx = \\frac{-b \\pm \\sqrt{b^2 - 4ac}}{2a}\n\\]");
    expect(out).toContain('class="md-math-wrap"');
    expect(out).toContain("katex-display");
  });

  it("does not treat currency like $5 and $10 as math", () => {
    const out = html("It costs between $5 and $10 today.");
    expect(out).not.toContain('class="md-math"');
    expect(document.body.textContent).toContain("It costs between $5 and $10 today.");
  });

  it("leaves an unclosed $ as plain text (streamed partial answer)", () => {
    const out = html("The cost is $5 and the formula $x = ");
    expect(out).not.toContain('class="md-math"');
    expect(document.body.textContent).toContain("$x =");
  });

  it("shows a subdued placeholder for not-yet-complete display math while streaming", () => {
    // The closing $$ has arrived but the body is mid-token (\frac wants two args) —
    // while streaming this reads as "building", never KaTeX's red parse error.
    const { container } = render(<Markdown text={"$$\\frac{a}{"} streaming />);
    const pending = container.querySelector(".md-math-pending");
    expect(pending).not.toBeNull();
    expect(pending?.textContent).toBe("building math render…");
    expect(container.querySelector(".katex-error")).toBeNull();
  });

  it("settles a still-malformed formula to its raw source (not a placeholder)", () => {
    // Once the turn is done (not streaming), an unrenderable formula degrades to its
    // raw source rather than holding the placeholder forever.
    const { container } = render(<Markdown text={"$$\\frac{a}{"} />);
    expect(container.querySelector(".md-math-pending")).toBeNull();
    expect(container.querySelector(".katex-error")).toBeNull();
    expect(document.body.textContent).toContain("\\frac{a}{");
  });

  it("typesets complete math normally even while streaming", () => {
    const { container } = render(<Markdown text={"$E = mc^2$"} streaming />);
    expect(container.querySelector(".md-math-pending")).toBeNull();
    expect(container.querySelector(".katex")).not.toBeNull();
  });

  it("keeps a $ inside inline code literal (no math typesetting)", () => {
    const out = html("Run `echo $PATH` to print it.");
    expect(out).toContain('<code class="md-code">echo $PATH</code>');
    expect(out).not.toContain('class="md-math"');
  });

  it("prefers the longest entity label and respects word boundaries", () => {
    const onEntity = vi.fn();
    render(
      <Markdown
        text="Odette Hopkins waved. Unodette is not a match."
        onEntity={onEntity}
        entities={[
          { entity_id: "short", label: "Odette", domain: "general" },
          { entity_id: "long", label: "Odette Hopkins", domain: "general" },
        ]}
      />,
    );
    // "Odette Hopkins" wins over the bare "Odette"; "Unodette" is not matched.
    fireEvent.click(screen.getByRole("button", { name: "Odette Hopkins" }));
    expect(onEntity).toHaveBeenCalledWith("long");
    expect(screen.getAllByRole("button")).toHaveLength(1);
  });

  // --- G: the computation marker (SHOW_THE_WORKING_PLAN.md W3) --------------

  const calc = (result: string) => ({
    payload: {
      view: "code_run",
      surface: "inline" as const,
      data: { code: "(2847 - 2633) * 12", result },
      refs: [],
    },
    brief: result,
  });

  it("renders [=n] as a tappable computation marker", () => {
    const onCalc = vi.fn();
    render(<Markdown text="That is $2,568[=1] a year." calcs={[calc("2568")]} onCalc={onCalc} />);
    const marker = screen.getByRole("button", { name: /working/ });
    expect(marker.textContent).toBe("\u01921");
    fireEvent.click(marker);
    expect(onCalc).toHaveBeenCalledWith(1, marker);
  });

  it("a marker that resolves to no call is dropped, never shown as a claim or as raw text", () => {
    // The rule that keeps a marker from asserting a computation that did not happen: the
    // model authors the marker, and everything shown comes from the persisted call. Two
    // computations here, so the DIGIT is load-bearing — it is the only thing that could say
    // which of them is meant, and [=3] names neither. The figure stays; the marker goes,
    // with the space before it, so the sentence reads as if it had never been written.
    const { container } = render(
      <Markdown text="That is 82 days [=3]." calcs={[calc("2568"), calc("99")]} />,
    );
    expect(container.querySelector(".md-calc")).toBeNull();
    expect(container.textContent).toBe("That is 82 days.");
  });

  it("forgives the digit when this message has only one computation to point at", () => {
    // Found on the box: the model numbers `[=n]` across the CONVERSATION while the surface
    // builds `calcs` per MESSAGE, so a second turn's only computation arrives as [=2] and
    // rendered as raw text next to the answer. One computation and one marker leaves the
    // digit nothing to disambiguate, so the marker resolves — and renders as ƒ1, the
    // position it actually is.
    const onCalc = vi.fn();
    const { container } = render(
      <Markdown text="≈ 22.46 inches[=2]" calcs={[calc("22.46")]} onCalc={onCalc} />,
    );
    const marker = container.querySelector(".md-calc");
    expect(marker).not.toBeNull();
    expect(marker?.textContent).toBe("\u01921");
    expect(container.textContent).not.toContain("[=2]");
    fireEvent.click(marker as Element);
    expect(onCalc).toHaveBeenCalledWith(1, marker);
  });

  it("will not guess when the message has several computations and several markers", () => {
    // The forgiveness is narrow on purpose. With two of each the digit is the only thing
    // distinguishing them, so a stray [=5] must stay text rather than be attached to
    // whichever call happens to be first — a marker on the WRONG computation is worse than
    // one that renders as prose.
    const { container } = render(
      <Markdown text="first[=1] and then[=5]." calcs={[calc("1"), calc("2")]} />,
    );
    expect(container.querySelectorAll(".md-calc")).toHaveLength(1);
    expect(container.textContent).not.toContain("[=5]");
    expect(container.textContent).toContain("and then.");
  });

  it("with no computations at all, a marker is dropped rather than left as [=1]", () => {
    const { container } = render(<Markdown text="biweekly is $5,030.40 [=1] gross." />);
    expect(container.querySelector(".md-calc")).toBeNull();
    expect(container.textContent).toBe("biweekly is $5,030.40 gross.");
  });

  it("never sends a computation marker down the footnote path", () => {
    // The owner saw a turn whose only tool was run_python render [=1] as "f1" and asked
    // whether it had become a web footnote. It had not: `ƒ1` IS the computation chip. This
    // pins that a resolved [=n] is the calc button and never a [^n] superscript, even when
    // the message also carries web sources numbered from 1.
    const { container } = render(
      <Markdown
        text="biweekly is $5,030.40[=1]."
        cites={[{ kind: "web", url: "https://irs.gov/a", title: "IRS" }]}
        calcs={[calc("5030.40")]}
      />,
    );
    expect(container.querySelector(".md-cite")).toBeNull();
    expect(container.querySelector(".md-webcite")).toBeNull();
    expect(container.querySelector(".md-calc")?.textContent).toBe("\u01921");
  });

  it("keeps computations in their own namespace, separate from source citations", () => {
    // `[^1]` means "this came from your note"; `[=1]` means "this came from arithmetic I
    // did". Different claims, so one numbering would hide which was which.
    const { container } = render(
      <Markdown
        text="The note says 5.15%[^1], so that is $2,568[=1]."
        cites={[{ kind: "note", noteId: "n1" }]}
        calcs={[calc("2568")]}
      />,
    );
    expect(container.querySelector(".md-cite")).not.toBeNull();
    expect(container.querySelector(".md-calc")).not.toBeNull();
  });
  // --- an arithmetic flag anchors on its NUMBER -----------------------------

  it("anchors an untraced number's flag right after the number, once", () => {
    // The arithmetic verdict's claims are bare numbers. On sentence boundaries they never
    // anchored, so each one fell to the end of the bubble as an anonymous ⚠ — three in a
    // row on the box, with nothing to say which figure each meant.
    const { container } = render(
      <Markdown
        text="That is 252.7 cm², and 252.7 again; 32138.49 mm² is fine."
        flags={[{ id: "ug-0", claim: "252.7", reason: "Not traced", kind: "arithmetic" as const }]}
      />,
    );
    const claims = container.querySelectorAll(".md-claim");
    expect(claims).toHaveLength(1);
    expect(claims[0]?.textContent).toBe("252.7");
    expect(container.querySelectorAll(".md-flag")).toHaveLength(1);
    expect(container.querySelector(".md-flag-fallback")).toBeNull();
    // Its hover title names the check it failed — never "your notes".
    expect(container.querySelector(".md-flag")?.getAttribute("title")).toBe(
      "unverified — not traced to a calculation",
    );
  });

  it("leaves a marker quoted in code alone", () => {
    // Dropping an unresolved marker is a PROSE rule: a `[=3]` inside a fenced block or
    // inline code is the owner's (or the model's) literal text and stays exactly as written.
    const { container } = render(
      <Markdown text={"Use `x[=3]` like so:\n\n```\ny = a [=3]\n```\n\nThat is 82 days [=3]."} />,
    );
    expect(container.querySelector(".md-code")?.textContent).toBe("x[=3]");
    expect(container.querySelector("pre")?.textContent).toContain("y = a [=3]");
    expect(container.textContent).toContain("That is 82 days.");
  });

  it("does not anchor a number flag inside a longer number", () => {
    const { container } = render(
      <Markdown
        text="In 1252.75 there is no match."
        flags={[{ id: "ug-0", claim: "252.7", reason: "Not traced", kind: "arithmetic" as const }]}
      />,
    );
    expect(container.querySelector(".md-claim")).toBeNull();
    // Unplaced, so it degrades to the end-of-bubble flag rather than mis-anchoring.
    expect(container.querySelector(".md-flag-fallback .md-flag")).not.toBeNull();
  });
});

describe("markSpots", () => {
  it("puts offsets where placeMarks will, so marks in one heading line share a spot", () => {
    const text = "# A heading here\n\nSome prose. More prose.";
    const spot = markSpots(text);
    expect(spot(4)).toBe(16);
    expect(spot(9)).toBe(16);
    expect(spot(4)).toBe(16);
    expect(spot(30)).toBe(30);
  });
});

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type PadFile, api } from "../api/client";
import { ArtifactsPanel } from "./ArtifactsPanel";
import { PadFileView, padLang, savedBy } from "./PadFiles";

const file = (version: number, lines = 2): PadFile => ({
  name: "video.html",
  size: 40,
  lines,
  version,
  updated_at: "2026-12-17T15:00:00Z",
});

describe("the pad in the Artifacts panel", () => {
  afterEach(() => vi.restoreAllMocks());

  it("lists desk files under their own heading with who saved each", async () => {
    vi.spyOn(api, "listPad").mockResolvedValue([
      file(2),
      { ...file(1), name: "desk/specs.csv", author: "helper:abc" },
    ]);
    render(<ArtifactsPanel messages={[]} sessionId="s1" onClose={vi.fn()} />);
    expect(await screen.findByText("Pad · 1")).toBeInTheDocument();
    expect(screen.getByText("Desk · 1")).toBeInTheDocument();
    expect(screen.getByText("specs.csv")).toBeInTheDocument();
    expect(screen.getByText(/by a helper/)).toBeInTheDocument();
  });

  it("names who saved a desk file, a builder as a helper is", () => {
    const labels = new Map([["c1", "Page"]]);
    expect(savedBy("builder:c1", labels)).toBe("by Page");
    expect(savedBy("builder:gone", labels)).toBe("by a builder");
    expect(savedBy("helper:gone", labels)).toBe("by a helper");
    expect(savedBy("reviewer:gone", labels)).toBe("by a reviewer");
    expect(savedBy("jerv")).toBe("shared by jerv");
    expect(savedBy("owner")).toBe("by you");
  });

  it("colors a file by its extension, and leaves an unknown one plain", () => {
    expect(padLang("video.html")).toBe("xml");
    expect(padLang("shots.py")).toBe("python");
    expect(padLang("notes.md")).toBe("markdown");
    expect(padLang("README")).toBe("text");
    expect(padLang("data.xyz")).toBe("text");
  });

  it("lists the chat's pad files and opens one as a numbered listing", async () => {
    vi.spyOn(api, "listPad").mockResolvedValue([file(2)]);
    vi.spyOn(api, "padVersions").mockResolvedValue([file(2), file(1, 1)]);
    const read = vi
      .spyOn(api, "readPad")
      .mockResolvedValue({ name: "video.html", version: 2, content: "<div>\n</div>\n" });
    render(<ArtifactsPanel messages={[]} sessionId="s1" onClose={vi.fn()} />);
    expect(await screen.findByText("Pad · 1")).toBeInTheDocument();
    expect(screen.queryByText(/Nothing here yet/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("video.html"));
    await waitFor(() =>
      expect(read).toHaveBeenCalledWith("s1", "video.html", undefined, undefined),
    );
    await waitFor(() => expect(document.querySelector(".md-gutter")?.textContent).toBe("1\n2"));
    expect(document.querySelector(".art-pad-code code")?.textContent).toBe("<div>\n</div>\n");
    fireEvent.click(screen.getByLabelText("Back to artifacts"));
    expect(screen.getByText("Pad · 1")).toBeInTheDocument();
  });

  it("reads an older version, shows its changes, and restores it", async () => {
    vi.spyOn(api, "padVersions").mockResolvedValue([file(3), file(2), file(1)]);
    const read = vi.spyOn(api, "readPad").mockImplementation(async (_s, name, version, diff) => ({
      name,
      version: version ?? 3,
      content: diff ? "--- a\n+++ b\n-old\n+new\n" : `text of v${version ?? 3}`,
      diff_from: diff ?? null,
    }));
    const restore = vi.spyOn(api, "restorePad").mockResolvedValue(file(4));
    const changed = vi.fn();
    render(<PadFileView sessionId="s1" name="video.html" onChanged={changed} />);
    expect(await screen.findByText("text of v3")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Version"), { target: { value: "2" } });
    expect(await screen.findByText("text of v2")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Changes"));
    await waitFor(() => expect(read).toHaveBeenLastCalledWith("s1", "video.html", 2, 1));
    expect(screen.queryByText("Copy")).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("Restore v2"));
    await waitFor(() => expect(restore).toHaveBeenCalledWith("s1", "video.html", 2));
    await waitFor(() => expect(changed).toHaveBeenCalled());
  });

  it("says when a version changed nothing", async () => {
    vi.spyOn(api, "padVersions").mockResolvedValue([file(2), file(1)]);
    vi.spyOn(api, "readPad").mockImplementation(async (_s, name, version, diff) => ({
      name,
      version: version ?? 2,
      content: diff ? "" : "same",
      diff_from: diff ?? null,
    }));
    render(<PadFileView sessionId="s1" name="video.html" />);
    await screen.findByText("same");
    fireEvent.click(screen.getByText("Changes"));
    expect(await screen.findByText("No changes from v1.")).toBeInTheDocument();
  });

  it("deletes a file on a second tap, and reads again as the chat moves on", async () => {
    const versions = vi.spyOn(api, "padVersions").mockResolvedValue([file(1)]);
    vi.spyOn(api, "readPad").mockResolvedValue({ name: "video.html", version: 1, content: "x" });
    const del = vi.spyOn(api, "deletePad").mockResolvedValue();
    const deleted = vi.fn();
    const { rerender } = render(
      <PadFileView sessionId="s1" name="video.html" stamp={1} onDeleted={deleted} />,
    );
    await screen.findByText("x");
    // One version: nothing to compare, so Changes stays off.
    expect(screen.getByText("Changes")).toBeDisabled();
    rerender(<PadFileView sessionId="s1" name="video.html" stamp={2} onDeleted={deleted} />);
    await waitFor(() => expect(versions).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByText("Delete"));
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("Delete file?"));
    await waitFor(() => expect(del).toHaveBeenCalledWith("s1", "video.html"));
    await waitFor(() => expect(deleted).toHaveBeenCalled());
  });
});

describe("what other chats lent this one", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows each with where it lives, and Unlink ends it", async () => {
    vi.spyOn(api, "listPad").mockResolvedValue([]);
    vi.spyOn(api, "linkedItems").mockResolvedValue([
      {
        item: {
          id: "i1",
          key: "doc:Notes",
          title: "Notes",
          kind: "document",
          mode: "edit",
          why: "",
        },
        maker: { id: "s9", title: "Pre-trade search" },
        live: true,
      },
      {
        item: {
          id: "i2",
          key: "img:old",
          title: "Old photo",
          kind: "image",
          mode: "read",
          why: "",
        },
        maker: { id: "s9", title: "Pre-trade search" },
        live: false,
      },
    ]);
    const unlink = vi.spyOn(api, "unlinkItem").mockResolvedValue();
    const open = vi.fn();
    render(<ArtifactsPanel messages={[]} sessionId="s1" onClose={vi.fn()} onOpenChat={open} />);
    expect(await screen.findByText("Linked from other chats")).toBeInTheDocument();
    expect(screen.getByText("↙ Pre-trade search · Can edit")).toBeInTheDocument();
    expect(screen.getByText(/No longer available/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Notes, from Pre-trade search" }));
    expect(open).toHaveBeenCalledWith("s9");
    expect(screen.getByRole("button", { name: "Old photo, from Pre-trade search" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Unlink Notes" }));
    expect(unlink).toHaveBeenCalledWith("i1");
    expect(screen.queryByText("Notes")).not.toBeInTheDocument();
  });
});

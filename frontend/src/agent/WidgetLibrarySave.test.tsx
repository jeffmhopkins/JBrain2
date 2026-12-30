import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type LibraryItem, api } from "../api/client";
import { WidgetLibrarySaveCard, parseSave } from "./WidgetLibrarySave";

afterEach(() => vi.restoreAllMocks());

const DIGEST = "d".repeat(64);

function data(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    session_id: "s1",
    widget_id: "w1",
    name: "wheres-the-iss",
    image_id: "img-1",
    title: "Where's the ISS",
    description: "The space station on a world map.",
    topic: "Space",
    digest: DIGEST,
    goes: {
      code_bytes: 5_700,
      sources: [{ name: "iss.json", host: "api.wheretheiss.at" }],
      files: [{ name: "land.txt", filename: "world-land.txt", size: 11_000 }],
      pad: true,
      pad_files: ["home-location.json"],
      inputs: 0,
      buttons: 0,
      alert: false,
    },
    existing: null,
    ...over,
  };
}

const SAVED: LibraryItem = {
  id: "lib-1",
  name: "wheres-the-iss",
  title: "ISS now",
  description: "",
  topic: "Space",
  domain: "general",
  hosts: [],
  sources: 1,
  files: [],
  inputs: 0,
  buttons: 0,
  alert: false,
  has_preview: true,
  preview_at: null,
  used_in: 0,
  created_at: "2026-12-27T18:00:00Z",
  updated_at: "2026-12-27T18:00:00Z",
};

function notSaved() {
  return vi.spyOn(api, "librarySavedFrom").mockResolvedValue({ item: null, digest: null });
}

describe("the save card", () => {
  it("says a helper's newest result goes with it and the helper stays", () => {
    notSaved();
    const goes = {
      ...(data().goes as Record<string, unknown>),
      research: { name: "outlook.json", hosts: ["reuters.com"] },
    };
    render(<WidgetLibrarySaveCard data={data({ goes })} refs={[]} />);
    expect(screen.getByText("Its helper’s newest result (outlook.json)")).toBeTruthy();
    expect(screen.getByText(/the helper stays here/)).toBeTruthy();
  });

  it("lists the pad files the code opens as going, and the rest as left out", () => {
    notSaved();
    const goes = {
      ...(data().goes as Record<string, unknown>),
      pad_files: ["notes.md"],
      pad_goes: [{ name: "spacex-logo.b64", size: 12_000 }],
    };
    render(<WidgetLibrarySaveCard data={data({ goes })} refs={[]} />);
    expect(screen.getByText("spacex-logo.b64")).toBeTruthy();
    expect(screen.getByText(/from the pad/)).toBeTruthy();
    expect(screen.getByText("The rest of its pad holds notes.md")).toBeTruthy();
    expect(screen.getByText(/go with it, into the pad/)).toBeTruthy();
  });

  it("lists what goes, says the pad stays out, and saves the owner's own words", async () => {
    notSaved();
    const save = vi.spyOn(api, "saveToLibrary").mockResolvedValue({ item: SAVED });
    render(<WidgetLibrarySaveCard data={data()} refs={[]} />);
    expect(screen.getByText("Save to the widget library")).toBeTruthy();
    expect(screen.getByText("Its code")).toBeTruthy();
    expect(screen.getByText("Fetches api.wheretheiss.at")).toBeTruthy();
    expect(screen.getByText("world-land.txt")).toBeTruthy();
    expect(screen.getByText("Its pad holds home-location.json")).toBeTruthy();
    expect(screen.getByText("left out")).toBeTruthy();
    expect(screen.getByText(/may need edits/)).toBeTruthy();
    expect(screen.getByText("Controls: none")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "ISS now" } });
    fireEvent.change(screen.getByLabelText("Topic"), { target: { value: "Sky" } });
    fireEvent.click(screen.getByRole("button", { name: "Save to library" }));
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith({
        widget_id: "w1",
        digest: DIGEST,
        title: "ISS now",
        description: "The space station on a world map.",
        topic: "Sky",
        replace_id: null,
        image_id: "img-1",
      }),
    );
    expect(await screen.findByText("Saved to the library")).toBeTruthy();
  });

  it("offers Replace when the name is the library's already", async () => {
    notSaved();
    const save = vi
      .spyOn(api, "saveToLibrary")
      .mockResolvedValueOnce({ item: null, taken: { id: "lib-1", title: "Where's the ISS" } })
      .mockResolvedValueOnce({ item: SAVED });
    render(<WidgetLibrarySaveCard data={data()} refs={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Save to library" }));
    expect(await screen.findByRole("button", { name: "Replace it" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Replace it" }));
    await waitFor(() =>
      expect(save).toHaveBeenLastCalledWith(expect.objectContaining({ replace_id: "lib-1" })),
    );
    expect(await screen.findByText("Saved to the library")).toBeTruthy();
  });

  it("forgets the clash once the name changes, so Save makes a new one", async () => {
    notSaved();
    const save = vi.spyOn(api, "saveToLibrary").mockResolvedValue({ item: SAVED });
    render(
      <WidgetLibrarySaveCard
        data={data({ existing: { id: "lib-1", title: "Where's the ISS" } })}
        refs={[]}
      />,
    );
    expect(screen.getByRole("button", { name: "Replace it" })).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "ISS at night" } });
    expect(screen.queryByRole("button", { name: "Replace it" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Save to library" }));
    await waitFor(() =>
      expect(save).toHaveBeenCalledWith(
        expect.objectContaining({ title: "ISS at night", replace_id: null }),
      ),
    );
  });

  it("shows a stale card's refusal and Not now saves nothing", async () => {
    notSaved();
    vi.spyOn(api, "saveToLibrary").mockRejectedValue(
      new ApiError(409, "This widget changed since this card. Ask Dave for a new one."),
    );
    render(<WidgetLibrarySaveCard data={data({ existing: null })} refs={[]} />);
    fireEvent.click(screen.getByRole("button", { name: "Save to library" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/changed since this card/);
    fireEvent.click(screen.getByRole("button", { name: "Not now" }));
    expect(screen.getByText("Not saved")).toBeTruthy();
  });

  it("reads as saved on reopen when the copy is of the widget it showed", async () => {
    vi.spyOn(api, "librarySavedFrom").mockResolvedValue({ item: SAVED, digest: DIGEST });
    render(<WidgetLibrarySaveCard data={data()} refs={[]} />);
    expect(await screen.findByText("Saved to the library")).toBeTruthy();
  });

  it("drops a card with no widget or digest", () => {
    expect(parseSave({ widget_id: "w1" })).toBeNull();
    expect(parseSave(data())?.goes.padFiles).toEqual(["home-location.json"]);
  });
});

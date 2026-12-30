import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../api/client";
import { WidgetShareSheet } from "./WidgetShareSheet";
import { parseWidgetSharePath, widgetShareUrl } from "./widgetShare";

const ITEM = { id: "w1", title: "Episode Countdown", hosts: [], files: [] };
const LINK = {
  id: "l1",
  created_at: "2026-12-29T22:00:00Z",
  last_viewed_at: null,
  view_count: 0,
};

describe("widget share links", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("parses only its own path", () => {
    expect(parseWidgetSharePath("/widget/s/abc_-1")).toBe("abc_-1");
    expect(parseWidgetSharePath("/widget/s/abc/")).toBe("abc");
    expect(parseWidgetSharePath("/chat/s/abc")).toBeNull();
    expect(parseWidgetSharePath("/widget/s/a/b")).toBeNull();
    expect(widgetShareUrl("tok")).toBe(`${window.location.origin}/widget/s/tok`);
  });

  it("mints a link and shows it once", async () => {
    vi.spyOn(api, "widgetShares").mockResolvedValue([]);
    const mint = vi.spyOn(api, "mintWidgetShare").mockResolvedValue({ ...LINK, token: "tok" });
    render(<WidgetShareSheet item={ITEM} onClose={vi.fn()} />);
    expect(screen.getByText(/at most every two minutes/)).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: /Create share link/ }));
    expect(await screen.findByText(`${window.location.origin}/widget/s/tok`)).toBeInTheDocument();
    expect(mint).toHaveBeenCalledWith("w1");
    expect(screen.getByText(/isn’t shown again/)).toBeInTheDocument();
  });

  it("names what a redraw reads", () => {
    vi.spyOn(api, "widgetShares").mockResolvedValue([]);
    render(
      <WidgetShareSheet
        item={{ ...ITEM, hosts: ["api.tvmaze.com"], files: [{}] }}
        onClose={vi.fn()}
      />,
    );
    expect(
      screen.getByText(/from the sites it fetches \(api\.tvmaze\.com\) and its files/),
    ).toBeInTheDocument();
  });

  it("lists older links and revokes one", async () => {
    vi.spyOn(api, "widgetShares").mockResolvedValue([{ ...LINK, view_count: 3 }]);
    const revoke = vi.spyOn(api, "revokeWidgetShare").mockResolvedValue();
    render(<WidgetShareSheet item={ITEM} onClose={vi.fn()} />);
    expect(await screen.findByText(/Opened 3 times/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Revoke" }));
    expect(await screen.findByText("Link revoked")).toBeInTheDocument();
    expect(revoke).toHaveBeenCalledWith("l1");
    expect(screen.queryByText(/Opened 3 times/)).not.toBeInTheDocument();
  });

  it("says why the box refused", async () => {
    vi.spyOn(api, "widgetShares").mockResolvedValue([]);
    vi.spyOn(api, "mintWidgetShare").mockRejectedValue(
      new ApiError(422, "It was saved from a health chat, so it can't be shared outside the box."),
    );
    render(<WidgetShareSheet item={ITEM} onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: /Create share link/ }));
    expect(await screen.findByText(/saved from a health chat/)).toBeInTheDocument();
  });
});

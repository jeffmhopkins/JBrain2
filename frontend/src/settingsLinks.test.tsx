import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DeviceSettingsScreen } from "./screens/DeviceSettingsScreen";
import { ServerSettingsScreen } from "./screens/ServerSettingsScreen";
import { CAMERA_SETTINGS, type SettingsLink, gmailReturn } from "./settingsLinks";

// App's half of a landing: the card a link names, opened on its category, as App renders it.
// Mounting the whole shell needs every screen's reads faked; the landing is what can go wrong.

function json(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function quietBox() {
  vi.stubGlobal(
    "fetch",
    vi.fn<typeof fetch>(async (input) => {
      const path = String(input);
      if (path === "/api/owner-devices") return json([]);
      if (path === "/api/sdr/radios") return json({ radios: [] });
      if (path === "/api/jcontrol") return json({ pcs: [] });
      if (path.startsWith("/api/cameras")) return json([]);
      if (path.startsWith("/api/settings/debug-tokens")) return json([]);
      if (path.startsWith("/api/feed/appointments")) return json({ enabled: false, token: null });
      return json({});
    }),
  );
}

function land(link: SettingsLink) {
  return link.card === "server-settings"
    ? render(<ServerSettingsScreen initialCategory={link.category} />)
    : render(
        <DeviceSettingsScreen
          deviceLabel="Phone"
          onLogout={() => {}}
          initialCategory={link.category}
        />,
      );
}

function row(title: string): HTMLElement {
  const names = [...document.querySelectorAll(".sl-name")].filter((n) => n.textContent === title);
  if (names.length !== 1) throw new Error(`${names.length} rows titled ${title}`);
  return names[0]?.closest("button") as HTMLElement;
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

describe("settings landings", () => {
  it("lands Gmail's Connect return on Server settings → Connections with the Gmail line open", async () => {
    quietBox();
    window.history.replaceState(null, "", "/settings?gmail=connected");
    const link = gmailReturn(window.location.search);
    expect(link).toEqual({ card: "server-settings", category: "connections" });
    if (!link) return;
    land(link);
    expect(row("Connections")).toHaveAttribute("aria-expanded", "true");
    expect(row("Gmail (Archivist)")).toHaveAttribute("aria-expanded", "true");
    expect(await screen.findByText("Gmail connected.")).toBeInTheDocument();
  });

  it("ignores an address with no Gmail outcome", () => {
    expect(gmailReturn("")).toBeNull();
    expect(gmailReturn("?notify=reminder&ref=r1")).toBeNull();
  });

  it("lands the cameras link on Device settings with Cameras open", () => {
    quietBox();
    expect(CAMERA_SETTINGS.card).toBe("device-settings");
    land(CAMERA_SETTINGS);
    expect(row("Cameras")).toHaveAttribute("aria-expanded", "true");
    expect(row("Phones & watch")).toHaveAttribute("aria-expanded", "false");
  });
});

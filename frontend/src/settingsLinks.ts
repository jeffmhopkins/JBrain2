// Where an outside flow or another screen's link lands in Server settings or Device settings.
// App opens the card and category these name; held apart from App so the landings are tested
// without mounting the whole shell.

import type { DeviceCategory } from "./screens/DeviceSettingsScreen";
import type { ServerCategory } from "./screens/ServerSettingsScreen";

export type SettingsLink =
  | { card: "server-settings"; category: ServerCategory }
  | { card: "device-settings"; category: DeviceCategory; panel?: string | undefined };

/** Gmail's Connect flow returns to /settings?gmail=…: its outcome shows on Connections. */
export function gmailReturn(search: string): SettingsLink | null {
  return new URLSearchParams(search).has("gmail")
    ? { card: "server-settings", category: "connections" }
    : null;
}

/** The cameras screen's "Add or change a camera" link. */
export const CAMERA_SETTINGS: SettingsLink = { card: "device-settings", category: "cameras" };

/** jpanel's pointer to Desk panels; with a panel, its line opens on Notices (a notice the box
 *  turned away for a switch there). */
export function panelSettings(panel?: string): SettingsLink {
  return { card: "device-settings", category: "panels", panel };
}

/** The GrowBot screen's pointer to who wears a robot and its calibration. */
export const GROWBOT_SETTINGS: SettingsLink = { card: "device-settings", category: "growbots" };

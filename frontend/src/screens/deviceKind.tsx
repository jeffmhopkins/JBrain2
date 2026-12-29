// What a device on the home network is, from its name alone: AdGuard and the LAN watch see an
// address and a hardware address, and only the name the owner or the router gave says more.
// Shared by the DNS devices and the watched ones (HomeNetworkScreen, LanDevices).

import { MonitorIcon, SmartphoneIcon, ThingIcon } from "../components/icons";

export type DeviceKind = "tv" | "phone" | "other";

const TV = /\b(tv|roku|fire ?stick|chromecast|google tv|apple tv|bravia|vizio|webos|tizen)\b/i;
const PHONE = /\b(phone|iphone|pixel|galaxy|android|ipad|tablet)\b/i;

export function deviceKind(name: string): DeviceKind {
  if (TV.test(name)) return "tv";
  if (PHONE.test(name)) return "phone";
  return "other";
}

/** The kind tile: a TV is amber, because the TVs are why the DNS screen exists. `phone` says
 *  a private Wi-Fi address, which is most often a phone, where the name says nothing. */
export function KindIcon({
  name,
  phone = false,
}: {
  name: string;
  phone?: boolean;
}) {
  const named = deviceKind(name);
  const kind = named === "other" && phone ? "phone" : named;
  return (
    <span className={`hn-kind${kind === "tv" ? " tv" : ""}`} aria-hidden="true">
      {kind === "tv" ? (
        <MonitorIcon size={20} />
      ) : kind === "phone" ? (
        <SmartphoneIcon size={20} />
      ) : (
        <ThingIcon size={20} />
      )}
    </span>
  );
}

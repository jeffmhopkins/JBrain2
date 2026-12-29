// Public widget-share URL helpers, isolated so the parse is unit-testable (main.tsx reads the
// live location; tests pass strings). The token is the path, as the chat share's is: no
// fragment, no redeem. The shell-less WidgetShareApp mounts on this path and reads the widget
// straight from the public /api/widget-share endpoint.

import { publicOrigin } from "../publicOrigin";

const SHARE_PATH = /^\/widget\/s\/([A-Za-z0-9_-]{1,128})\/?$/;

/** The public copy-link for a widget share token. */
export function widgetShareUrl(token: string): string {
  return `${publicOrigin()}/widget/s/${encodeURIComponent(token)}`;
}

/** The share token if `pathname` is a widget-share path (/widget/s/{token}), else null. */
export function parseWidgetSharePath(pathname: string = window.location.pathname): string | null {
  const match = SHARE_PATH.exec(pathname);
  return match ? (match[1] as string) : null;
}

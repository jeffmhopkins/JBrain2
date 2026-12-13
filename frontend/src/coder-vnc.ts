// The Coder desktop viewer's entry (coder-vnc.html): served with a `sandbox` CSP and framed
// with `sandbox="allow-scripts"`, so it runs with an opaque origin and none of the owner's
// cookies or storage (CODER_SESSIONS_PLAN C6b).

import RFB from "@novnc/novnc";
import { startViewer } from "./coder/vncViewer";

const target = document.getElementById("screen");
if (target) {
  startViewer({ win: window, target, Rfb: RFB, socket: (url) => new WebSocket(url) });
}

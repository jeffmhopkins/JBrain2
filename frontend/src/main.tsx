import { registerSW } from "virtual:pwa-register";
import { StrictMode, Suspense, lazy } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { parseChatSharePath } from "./agent/chatShare";
import { parseWidgetSharePath } from "./agent/widgetShare";
import { AssistApp, isAssistPath } from "./assist/AssistApp";
import { initDictationGate } from "./dictationGate";
import { initFontScale } from "./fontScale";
import { GuidedIntakeApp } from "./intake/GuidedIntakeApp";
import { parseIntakePath } from "./intake/share";
import { parseJlaunchSharePath } from "./jlaunch/share";
import { initLocationCapture } from "./location";
import { parseMcSharePath } from "./minecraftMapSource";
import { parseResearchSharePath } from "./research/share";
import { parseSeatPath } from "./rpg/seat/link";
import { ChatShareApp } from "./screens/ChatShareApp";
import { JlaunchShareApp } from "./screens/JlaunchShareApp";
import { McShareApp } from "./screens/McShareApp";
import { ResearchShareApp } from "./screens/ResearchShareApp";
import { WidgetShareApp } from "./screens/WidgetShareApp";
import { initScrollActivity } from "./scrollActivity";
import { armUpdateChecks } from "./swUpdate";
import { initTheme } from "./theme";
import "./styles/tokens.css";
import "./styles.css";
// JHealth on its own: styles.css sits at biome's 1 MiB file limit.
import "./styles/food.css";
import "./styles/theme-background.css";
import "./styles/location-tiles.css";
import "./styles/widget-tasks.css";
import "./styles/widget-library.css";
import "./styles/widget-helpers.css";
import "./styles/cast-float.css";
import "./styles/box-fade.css";
import "./styles/midturn-read.css";
import "./styles/helper-lanes.css";
import "./styles/vitals-render.css";
import "./styles/favorites.css";
import "./styles/x-post-card.css";

// A player's seat link carries the whole RPG table; loading it only on that path keeps it
// out of the main bundle, which the service worker precaches only under 2 MiB.
const SeatApp = lazy(() => import("./rpg/seat/SeatApp").then((m) => ({ default: m.SeatApp })));

// Resolve the theme before first paint so there is no flash of wrong theme. A shared
// Minecraft map opens in Dark+ for a recipient who never picked a theme: the map tiles
// read best on dark, and the stronger edges keep its floating controls legible.
initTheme(parseMcSharePath() ? "dark-bright" : "system");
initFontScale();
initDictationGate();
initScrollActivity();

// When the app asks whether a new build exists — `swUpdate` carries the reasoning, and
// the short version is that the hourly timer alone left the owner on the previous bundle
// for up to an hour after a deploy, reporting a defect that had already shipped.
registerSW({
  immediate: true,
  onRegisteredSW(_url, registration) {
    if (registration) armUpdateChecks(registration);
  },
});

const container = document.getElementById("root");
if (!container) throw new Error("Missing #root element");

// A share-link path mounts its scoped recipient app instead of the full owner app, so a
// recipient sees only that one shared thing. Matching on the path alone (not a #t= secret)
// means a reload after the secret is stripped still opens it via the redeemed cookie,
// rather than dropping to the owner login. An /intake path mounts the guided-intake
// stepper, which redeems the #t= fragment secret.
function pickRoot(): JSX.Element {
  if (parseResearchSharePath()) return <ResearchShareApp />;
  if (parseJlaunchSharePath()) return <JlaunchShareApp />;
  // A /mc/s/{token} path is a shared Minecraft map: view-only, nothing else on the box.
  if (parseMcSharePath()) return <McShareApp />;
  // A /chat/s/{token} path is a shared chat: the one conversation, read-only.
  if (parseChatSharePath()) return <ChatShareApp />;
  // A /widget/s/{token} path is a shared library widget: its picture, nothing else.
  if (parseWidgetSharePath()) return <WidgetShareApp />;
  if (parseIntakePath()) return <GuidedIntakeApp />;
  // An /rpg/seat path is a guest playing one RPG seat (#t= token): that seat, nothing else.
  if (parseSeatPath())
    return (
      <Suspense fallback={null}>
        <SeatApp />
      </Suspense>
    );
  // The phone's power-button sheet: the owner's, signed in by the Android app before it loads.
  if (isAssistPath()) return <AssistApp />;
  // Owner app only. Warm the geolocation fix here — NOT at module load — so a public
  // share/intake recipient (a scoped surface above) is never prompted for location; only the
  // owner's own app, which can attach coordinates to a note, asks. (On by default; Settings toggle.)
  initLocationCapture();
  return <App />;
}

createRoot(container).render(<StrictMode>{pickRoot()}</StrictMode>);

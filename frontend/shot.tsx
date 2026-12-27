import { createRoot } from "react-dom/client";
import "./src/styles/tokens.css";
import "./src/styles.css";
import "./src/styles/location-tiles.css";
import "leaflet/dist/leaflet.css";
import { initTheme } from "./src/theme";
import { LocationScreen } from "./src/screens/LocationScreen";
initTheme("system");
createRoot(document.getElementById("root")!).render(<div className="screen" style={{ height: "100vh", overflow: "auto" }}><LocationScreen /></div>);

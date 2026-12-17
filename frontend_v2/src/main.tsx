import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { legacyTarget } from "./navigation";

const target = legacyTarget(location);
if (target) history.replaceState(null, "", target);

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);

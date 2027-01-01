import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./index.css";
import { keepPresses, ringForKeys } from "@/lib/press";
import { restoreZoom } from "@/lib/zoom";

document.documentElement.setAttribute("data-dir", "paper");

restoreZoom();
keepPresses();
ringForKeys();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

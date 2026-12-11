import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./index.css";
import { restoreZoom } from "@/lib/zoom";

document.documentElement.setAttribute("data-dir", "paper");

restoreZoom();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

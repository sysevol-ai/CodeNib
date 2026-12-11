"use client";

import { useState, type ReactNode } from "react";
import { AppLink } from "@/lib/router";
import { assetUrl, guardHome, homeRepository, isLocalWiki } from "@/lib/runtime";
import { AGENT_SETUP_URL } from "@/components/AgentSetup";
import { recordExperience } from "@/lib/experience";

function ShareButton() {
  const [done, setDone] = useState(false);
  return (
    <button
      className="btn-primary"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(window.location.href);
          setDone(true);
          setTimeout(() => setDone(false), 1200);
        } catch {}
      }}
    >
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <circle cx="18" cy="5" r="3" />
        <circle cx="6" cy="12" r="3" />
        <circle cx="18" cy="19" r="3" />
        <path d="M8.6 13.5l6.8 4M15.4 6.5l-6.8 4" />
      </svg>
      <span className="share-label">{done ? "Copied" : "Share"}</span>
    </button>
  );
}

export default function Header({
  center,
  actions,
}: {
  center?: ReactNode;
  actions?: ReactNode;
}) {
  // A published Wiki holds one repository at the site root: the brand opens
  // its Overview and there is no list of Wikis to browse.
  const home = homeRepository();
  return (
    <header className="site-header">
      <AppLink href="/" className="brand">
        <img className="brand-logo" src={assetUrl("/codenib-logo-dark.svg")} alt="CodeNib" width={101} height={32} />
        {/* A phone keeps the nib alone, so the page's own controls fit. */}
        <img className="brand-mark" src={assetUrl("/codenib-icon.svg")} alt="CodeNib" width={23} height={28} />
      </AppLink>
      {center}
      <div className="header-right">
        {guardHome() && <AppLink className="header-link" href="/guard">Guard cases</AppLink>}
        {/* A local Wiki's home already lists its repositories. */}
        {!home && !isLocalWiki() && (
          <AppLink className="header-link" href="/browse">{guardHome() ? "Wikis" : "Browse"}</AppLink>
        )}
        <a className="header-link agent-setup-link" href={AGENT_SETUP_URL} target="_blank" rel="noreferrer" onClick={() => recordExperience("agent_setup_open")}>
          Use with your agent
        </a>
        <a
          className="header-link"
          href="https://docs.codenib.ai"
          target="_blank"
          rel="noreferrer"
        >
          Docs
        </a>
        {actions}
        <ShareButton />
      </div>
    </header>
  );
}

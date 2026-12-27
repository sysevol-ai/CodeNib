import { useCallback, useEffect, useRef, useState } from "react";
import type { Task } from "./model";
import { repoPath, useStore } from "./store";

/** What tokens, money and turns a run came to. */
export interface Usage {
  input_tokens?: number;
  output_tokens?: number;
  cost_usd?: number;
  turns?: number;
}

export type PartState = "waiting" | "running" | "joining" | "fixing" | "in" | "failed" | "stopped" | "blocked";

/** A symbol a part changes, where it is and what uses it. */
export interface Place {
  path: string;
  start: number;
  end: number;
  name: string;
  uses: { path: string; line: number; in: string }[];
  more: number;
}

/** One step on a track: when it was, and how many lines an edit changed. */
export interface Mark {
  at: string;
  kind: "read" | "run" | "edit";
  what: string;
  lines: number;
}

export interface CrewPart {
  id: string;
  title: string;
  text: string;
  files: string[];
  creates: string[];
  symbols: string[];
  after: string[];
  wave: number;
  places: Place[];
  state: PartState;
  /** The task its agent works in; "" until it starts. */
  task: string;
  note: string;
  /** When it was merged into the one change. */
  joined?: string;
  run?: {
    status: Task["status"];
    progress: string;
    started: string;
    finished: string;
    marks: Mark[];
    seconds: number;
    usage: Usage;
    checks: { status?: string; summary?: string };
    files: { path: string; added: number; deleted: number }[];
  };
}

/** `to` waits for `from`; `beside`: both change one file at the same time. */
export interface CrewLink {
  from: string;
  to: string;
  kind: "uses" | "after" | "file" | "beside";
  why: string;
}

/** Several agents on one goal, as the service reports them. */
export interface Crew {
  id: string;
  goal: string;
  summary: string;
  verdict: { solo?: boolean; why?: string; notes?: string[]; proposed?: number };
  parts: CrewPart[];
  links: CrewLink[];
  alerts: { at: string; parts: string[]; path: string; line: number; told: string }[];
  started: string;
  finished: string;
  stopping: boolean;
  /** The service's clock when it answered. */
  now: string;
  planning: { started: string; marks: Mark[] };
  measured: { usage: Usage; agent_seconds: number; wall_seconds: number };
}

export const working = (part: CrewPart) => ["running", "joining", "fixing"].includes(part.state);

/** A crew, read again while its agents work. */
export function useCrew(repo: string, lead: Task) {
  const { data, call } = useStore();
  const base = repoPath(data[repo], `/crews/${lead.id}`);
  const [crew, setCrew] = useState<Crew | null>(null);
  const [missing, setMissing] = useState(false);
  const asking = useRef(false);
  const read = useCallback(async () => {
    if (!base || asking.current) return;
    asking.current = true;
    try {
      setCrew(await call<Crew>(repo, "GET", base));
      setMissing(false);
    } catch {
      setMissing(true); // The next look tries again.
    } finally {
      asking.current = false;
    }
  }, [base, call, repo]);
  // The stage too: each one brings something new to read.
  const stage = lead.stage ?? "";
  useEffect(() => {
    void read();
    if (!stage || stage === "ready") return;
    const timer = window.setInterval(() => void read(), 1000);
    return () => window.clearInterval(timer);
  }, [read, stage, lead.status]);
  return { crew, setCrew, missing, base };
}

/** 12_400 → "12.4k". */
export function short(n: number): string {
  if (n < 1000) return String(n);
  if (n < 1_000_000) return `${(n / 1000).toFixed(n < 10_000 ? 1 : 0)}k`;
  return `${(n / 1_000_000).toFixed(1)}M`;
}

export function clock(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
}

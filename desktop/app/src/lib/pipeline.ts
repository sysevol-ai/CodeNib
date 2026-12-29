export type Control = "split" | "fused" | "matched";
export type Schedule = Control | "persistent";
export type Mode = "eager" | "graph";
type Reading = { ratio: number; verdict: "faster" | "overlap" | "slower" };
export type Trial = Record<Mode, Record<Schedule, number[]>> & {
  side: number;
  blocks: number;
  repeats: number;
  error: number;
  graph_error?: number | null;
  against: Record<Control, Record<Mode, Reading>>;
};
type Counters = { read: number; write: number; active: number; sm: number };
export interface Pipeline {
  chip: string;
  complete: boolean;
  failed: string;
  measured: string;
  sms: number;
  resident: number;
  source: string;
  program: { file: string; sha256: string };
  at: string;
  branch: string;
  environment: Record<string, string>;
  current: boolean;
  runs: number;
  trials: Trial[];
  stages: Record<Schedule, string[]>;
  counters: Partial<Record<Schedule, Counters[]>>;
  resources: Record<string, { registers: number; shared: number; local: number }>;
  profile_error: string;
}

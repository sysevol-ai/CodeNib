import { useSyncExternalStore } from "react";

// What the app can do but does not offer unasked: it is here to be tried, and
// has not earned its place in the window. Turned on from the command palette.

export const EXPERIMENTS = {
  /** Several agents on one goal. In our one closed test (103 tasks) a crew
   *  finished fewer of them than a single agent did: 51.5 to 53.4% against
   *  59%. */
  crew: "Crew: several agents on one goal",
} as const;

export type Experiment = keyof typeof EXPERIMENTS;

const KEY = "codenib.experiments";
const heard = new Set<() => void>();

const read = () => localStorage.getItem(KEY) ?? "";

export const isOn = (name: Experiment) => read().split(",").includes(name);

export function setExperiment(name: Experiment, on: boolean) {
  const now = new Set(read().split(",").filter(Boolean));
  if (on) now.add(name);
  else now.delete(name);
  localStorage.setItem(KEY, [...now].join(","));
  heard.forEach((tell) => tell());
}

const listen = (tell: () => void) => (heard.add(tell), () => void heard.delete(tell));

export function useExperiment(name: Experiment): boolean {
  return useSyncExternalStore(listen, () => isOn(name));
}

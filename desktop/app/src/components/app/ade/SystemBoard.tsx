import { Activity, Pause, Play } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent, type ReactNode } from "react";
import { ExperimentLayout } from "./ExperimentLayout";
import { compare, selected, short, targetsOf, time, us, type Experiment, type Gpu } from "./model";
import { Sweep, Device } from "./Overview";
import { Bandwidth, Gap } from "./Evidence";
import { Details } from "./Details";
import { Path } from "./Path";
import { Code, touched } from "./Code";
import { Versions, type Choice } from "./Versions";

interface Props {
  experiments: Experiment[];
  gpu?: Gpu;
  running?: boolean;
  failure?: string;
  onPair?: (e?: Experiment) => void;
  onDraft?: (text: string) => void;
  onLine?: (e: Experiment, file: string, line: number) => void;
  replay?: ReactNode;
  header?: ReactNode;
}

function Options({ label, items, value, pick }: { label: string; items: string[][]; value: string; pick: (v: string) => void }) {
  if (items.length < 2) return null;
  return (
    <div className="ade-options" role="group" aria-label={label}>
      <span>{label}</span>
      {items.map(([k, name]) => (
        <button key={k} aria-pressed={value === k} title={name} onClick={() => pick(k)}>
          {short(name)}
        </button>
      ))}
    </div>
  );
}

function groupOf(e: Experiment) {
  return JSON.stringify([e.file, e.files, e.chip.name]);
}
function key(e: Experiment) {
  return JSON.stringify([e.at, e.source]);
}
function Board({
  e,
  groups,
  choose,
  props,
  version,
  pickVersion,
}: {
  e: Experiment;
  groups: Experiment[];
  choose: (e: Experiment) => void;
  props: Props;
  version: Choice;
  pickVersion: (c: Choice) => void;
}) {
  const cand = version.cand;
  const [targetIndex, setTarget] = useState(0),
    [against, setBase] = useState(version.base),
    [timing, setTiming] = useState(""),
    [idx, pick] = useState<number>();
  const [lit, light] = useState(""),
    [over, setOver] = useState<number>();
  const [drawer, open] = useState(""),
    [playing, play] = useState(false);
  const targets = targetsOf(e),
    t = targets[targetIndex] ?? targets[0];
  const bases = e.chain.slice(0, e.chain.indexOf(cand));
  const from = bases.includes(against) ? against : bases[bases.length - 1],
    at = targets.indexOf(t),
    clock = timing in t.modes ? timing : Object.keys(t.modes)[0];
  const s = useMemo(() => compare(e, at, from, clock, cand), [e, at, from, clock, cand]);
  const { base, mode, points, count, b, c, ref, field, timingRef } = s;
  const i = Math.min(count - 1, idx ?? s.best);
  // The size pointed at moves often: what does not show it is not drawn again.
  const sel = useMemo(() => (count ? selected(s, i) : undefined), [s, i, count]);
  const lines = useMemo(() => (sel ? touched(sel) : {}), [sel]);
  const { running, failure, gpu } = props;
  const available = props.experiments.filter((r) => groupOf(r) === groupOf(e));
  const select = useCallback((j: number) => {
    pick(j);
    play(false);
  }, []);
  useEffect(() => {
    if (!playing) return;
    const id = setTimeout(() => {
      if (i === count - 1) play(false);
      else pick(i + 1);
    }, 550);
    return () => clearTimeout(id);
  }, [playing, i, count]);
  const rail = groups.length > 1 ? <Versions groups={groups} value={version} pick={pickVersion} keyOf={key} at={over ?? i} size={select} /> : undefined;
  const toolbar = (
    <>
      <strong>
        <Activity /> System ADE
      </strong>
      {groups.length > 1 && !rail && (
        <nav aria-label="Experiments" className="ade-tabs">
          {groups.map((r) => {
            const v = targetsOf(r)[0].variants,
              title = v[r.candidate].label + " vs " + v[r.base].label;
            return (
              <button
                key={groupOf(r)}
                aria-pressed={groupOf(r) === groupOf(e)}
                onClick={() => choose(r)}
                title={r.file + " · " + title}
                data-ref={r.source + " · " + r.file}
              >
                <span className="ade-tab-name">{short(title, 32)}</span>
                <span className="ade-tab-short">{short(title.replace(/\.cu\b/g, ""), 20)}</span>
              </button>
            );
          })}
        </nav>
      )}
      <div className="ade-space" />
      <span className="ade-chip" data-ref={ref("chip.name")}>
        {e.chip.name}
      </span>
      {props.replay && e.digest ? (
        props.replay
      ) : (
        <button
          className="ade-play"
          disabled={!count || running}
          onClick={() => {
            if (!playing) pick(0);
            play(!playing);
          }}
        >
          {playing ? <Pause /> : <Play />}
          {playing ? "Pause" : "Replay"}
        </button>
      )}
    </>
  );
  const switches = (
    <>
      <div className="ade-controls">
        <Options
          label="Kernel"
          items={targets.map((a, j) => [String(j), a.name || ""])}
          value={String(targetIndex)}
          pick={(v) => {
            setTarget(Number(v));
            play(false);
          }}
        />
        <Options label="Against" items={bases.map((k) => [k, t.variants[k].label])} value={base} pick={setBase} />
        <Options
          label="Timing"
          items={Object.entries(t.modes).map(([k, m]) => [k, m.label])}
          value={Object.keys(t.modes).find((k) => t.modes[k] === mode)!}
          pick={setTiming}
        />
      </div>
      {running && <span data-ref={timingRef()}>Measuring · {count} points</span>}
      {gpu && gpu.foreign > 0 && (
        <span className="ade-notice" data-ref={gpu.source + ".foreign"}>
          {gpu.foreign} foreign processes · paused
        </span>
      )}
      {failure && (
        <p className="ade-notice" role="alert">
          {failure}
        </p>
      )}
      {running && (
        <div className="ade-progress">
          <i style={{ width: (100 * count) / e.sweep.length + "%" }} />
        </div>
      )}
    </>
  );
  return (
    <>
      <ExperimentLayout
        toolbar={toolbar}
        rail={rail}
        controls={switches}
        question={
          <span data-ref={field("variants")}>
            Does {short(c.label)} beat {short(b.label)}?
          </span>
        }
        answer={<span data-ref={timingRef()}>{s.answer}</span>}
        reason={
          <span data-ref={timingRef(i, "Derived · largest absolute median change along $.chain and launch plan differences")}>
            {sel?.reason || t.failed}
          </span>
        }
        selection={
          sel && (
            <>
              <strong data-ref={timingRef(i)}>{points[i].ratio.toFixed(2)}×</strong>
              <span data-ref={ref("sweep[" + i + "]")}>
                {us(sel.value(base))} → {us(sel.value(cand))} µs at {points[i].n}² · {points[i].verdict}
              </span>
            </>
          )
        }
      >
        {sel && (
          <>
            <Sweep s={sel} pick={select} over={over} onOver={setOver} />
            <Path s={sel} lines={lines} lit={lit} light={light} />
            <Code s={sel} onDraft={props.onDraft} lit={lit} light={light} />
            <Device s={sel} />
            <section className="ade-evidence" aria-label="Evidence">
              <Gap s={sel} />
              <Bandwidth s={sel} pick={select} over={over} onOver={setOver} />
            </section>
          </>
        )}
        <footer className="ade-footer">
          <span title={e.file} data-ref={ref("measured", "$.file · $.chip.name · $.runs")}>
            {short(e.file, 36)} · {time(e)} · {e.runs} runs
          </span>
          <span data-ref={ref("margin")}>Win requires disjoint ranges and &gt;{e.margin * 100}%</span>
          {e.error != null && <span data-ref={ref("error", "Maximum recorded absolute error")}>FP64 error {e.error.toExponential(1)}</span>}
          {!e.current && <span className="ade-notice">Source changed</span>}
          {e.notes?.map((n, j) => (
            <span className="ade-notice" key={j} data-ref={ref("notes[" + j + "]")}>
              {n}
            </span>
          ))}
          <div className="ade-space" />
          {props.header}
          {props.onPair && <button onClick={() => props.onPair?.(e)}>Kernel pairs</button>}
          {sel &&
            [...(e.evidence?.spec ? ["Roofline"] : []), "SASS", "Runs", "Source"].map((k) => (
              <button key={k} onClick={() => open(k)}>
                {k}
              </button>
            ))}
        </footer>
      </ExperimentLayout>
      {drawer && sel && (
        <Details
          kind={drawer}
          s={sel}
          runs={available}
          change={(r) => {
            open("");
            choose(r);
          }}
          close={() => open("")}
          onDraft={props.onDraft}
          onLine={props.onLine}
        />
      )}
    </>
  );
}

export function SystemBoard(props: Props) {
  const [chosen, choose] = useState("");
  const [version, pickVersion] = useState<Choice>();
  const tip = useRef<HTMLDivElement>(null);
  const { experiments } = props;
  const groups = useMemo(() => experiments.filter((e, j) => experiments.findIndex((r) => groupOf(r) === groupOf(e)) === j), [experiments]);
  const e = experiments.find((r) => key(r) === chosen) ?? groups[0];
  const v: Choice = version && e && key(e) === version.key ? version : { key: e ? key(e) : "", cand: e?.candidate ?? "", base: e?.base ?? "" };
  function trace(ev: PointerEvent<HTMLElement>) {
    const node = tip.current!,
      target = (ev.target as Element).closest<HTMLElement>("[data-ref]");
    node.hidden = !target;
    if (!target) return;
    if (node.dataset.of !== target.dataset.ref) {
      // What it is, what is known of it, and last where that is written down.
      node.dataset.of = target.dataset.ref!;
      node.replaceChildren(
        ...target.dataset.ref!.split("\n").map((line, j, all) => {
          const row = document.createElement(line.includes(" · $.") || line.includes("→ experiment.json") ? "small" : j || all.length === 1 ? "span" : "strong");
          row.textContent = line;
          return row;
        }),
      );
    }
    node.style.left = Math.max(8, Math.min(ev.clientX + 12, innerWidth - 368)) + "px";
    node.style.top = (ev.clientY > innerHeight / 2 ? ev.clientY - 12 : ev.clientY + 20) + "px";
    node.style.transform = ev.clientY > innerHeight / 2 ? "translateY(-100%)" : "";
  }
  return (
    <section
      className="ade"
      aria-label="System ADE"
      onPointerMove={trace}
      onPointerLeave={() => (tip.current!.hidden = true)}
      onClickCapture={() => (tip.current!.hidden = true)}
    >
      {e ? (
        <Board
          key={key(e) + (v.cand || "")}
          e={e}
          choose={(r) => {
            choose(key(r));
            pickVersion(undefined);
          }}
          groups={groups}
          props={props}
          version={v}
          pickVersion={(c) => {
            choose(c.key);
            pickVersion(c);
          }}
        />
      ) : (
        <ExperimentLayout
          toolbar={
            <>
              <strong>
                <Activity /> System ADE
              </strong>
              <div className="ade-space" />
              {props.header}
              {props.onPair && <button onClick={() => props.onPair?.()}>Kernel pairs</button>}
              {props.replay}
            </>
          }
          question="Experiment evidence"
          answer={props.running ? "Waiting for the first point." : props.failure ? "Measurement failed." : "No measurements yet."}
          reason={props.failure || "Import a measured run to compare variants."}
        >
          {null}
        </ExperimentLayout>
      )}
      <div className="ade-tip" ref={tip} hidden />
    </section>
  );
}

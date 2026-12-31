import type { Pipeline } from "@/lib/pipeline";
import { Play } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { message } from "@/lib/backend";
import type { Pair } from "@/lib/kernelPair";
import { draftThread } from "@/lib/newThreads";
import { checkoutOf } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";
import { KernelLab } from "./KernelLab";

export function CudaWorkspace({
  repo,
  pairs,
  pipelines,
  systems,
  experiments,
  reload,
  add,
}: {
  repo: string;
  pairs: Pair[];
  pipelines: Pipeline[];
  experiments?: import("./ade/model").Experiment[];
  systems?: import("./ade/model").SystemData[];
  reload: () => void;
  add: ReactNode;
}) {
  const { data, call, go } = useStore();
  const path = repoPath(data[repo], "/datapaths");
  const [files, setFiles] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [gpu, setGpu] = useState<import("./ade/model").Gpu>();
  const [canReplay, setCanReplay] = useState(false);
  const [running, setRunning] = useState(false);
  const [failure, setFailure] = useState("");
  const [open, setOpen] = useState(false);
  const [view, setView] = useState({ revision: 0, showPairs: false });
  useEffect(() => {
    if (!path) return;
    let alive = true;
    const refresh = () =>
      void call<{ cuda?: string[]; pipeline?: boolean; gpu?: import("./ade/model").Gpu }>(repo, "GET", `${path}/kernels`)
        .then((result) => {
          if (!alive) return;
          setGpu(result.gpu?.observed ? { ...result.gpu, source: "GET /datapaths/kernels · $.gpu" } : undefined);
          setFiles(result.cuda ?? []);
          setCanReplay(!!result.pipeline);
        })
        .catch(() => {
          if (alive) {
            setFiles([]);
            setGpu(undefined);
            setCanReplay(false);
          }
        });
    refresh();
    const timer = canReplay ? window.setInterval(refresh, 15000) : undefined;
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [call, path, repo, open, canReplay]);
  useEffect(() => {
    if (!busy && !running) return;
    const id = window.setInterval(reload, 500);
    return () => window.clearInterval(id);
  }, [busy, running, reload]);

  async function compare(form: FormData) {
    setBusy(true);
    setView(({ revision }) => ({ revision: revision + 1, showPairs: true }));
    try {
      const got = await call<{ verdict: string }>(repo, "POST", `${path}/cuda`, {
        base: form.get("base"),
        candidate: form.get("candidate"),
        profile: form.has("profile"),
      });
      toast(`Kernel comparison · ${got.verdict}`);
      setOpen(false);
    } catch (e) {
      toast.error(message(e));
    } finally {
      setBusy(false);
      reload();
    }
  }
  async function replay() {
    setFailure("");
    setRunning(true);
    try {
      await call(repo, "POST", `${path}/pipeline`, {});
      setView(({ revision }) => ({ revision: revision + 1, showPairs: false }));
      toast("Measured all four schedules");
    } catch (e) {
      setFailure(message(e));
    } finally {
      setRunning(false);
      reload();
    }
  }
  if (files.length < 2 && !pairs.length && !pipelines.length && !canReplay) return null;
  return (
    <KernelLab
      key={view.revision}
      showPairs={view.showPairs}
      pairs={pairs}
      systems={systems}
      experiments={experiments}
      gpu={gpu}
      running={running}
      failure={failure}
      canReplay={canReplay}
      pipelines={pipelines}
      header={add}
      replay={
        canReplay && (
          <button className="dp-add" disabled={busy || running || !gpu || gpu.foreign > 0} onClick={() => void replay()}>
            <Play />
            {running ? "Measuring…" : "Run pipeline"}
          </button>
        )
      }
      onLine={(pair, file, line) => go({ kind: "files", repo, page: "", file, line, checkout: checkoutOf(repo, pair.at || undefined) })}
      onDraft={(text) => {
        draftThread(repo, text);
        go({ kind: "start", repo });
      }}
      action={
        <>
          {files.length > 1 && (
            <button type="button" className="dp-add" onClick={() => setOpen(!open)} disabled={busy || running}>
              <Play />
              {busy ? "Comparing…" : open ? "Cancel" : "Compare CUDA"}
            </button>
          )}
          {open && (
            <form
              className="ka-run"
              onSubmit={(event) => {
                event.preventDefault();
                void compare(new FormData(event.currentTarget));
              }}
            >
              {(["base", "candidate"] as const).map((key, i) => (
                <label key={key}>
                  {i ? "Edit" : "Base"}
                  <select name={key} defaultValue={files.includes(pairs[0]?.[key].file) ? pairs[0][key].file : files[i]} disabled={busy || running}>
                    {files.map((file) => (
                      <option key={file}>{file}</option>
                    ))}
                  </select>
                </label>
              ))}
              <label>
                <input type="checkbox" name="profile" defaultChecked disabled={busy || running} /> Nsight Compute
              </label>
              <button type="submit" className="dp-ask" disabled={busy || running || !gpu || gpu.foreign > 0}>
                Run on GPU
              </button>
              <span className="dp-quiet">Run trusted float matrix kernels only · 32 × 8 threads per 32 × 32 tile</span>
            </form>
          )}
        </>
      }
    />
  );
}

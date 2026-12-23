import { ExternalLink, LoaderCircle, RotateCw, Square } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { backend, message } from "@/lib/backend";
import { placeOf } from "@/lib/openFiles";
import { useShown, withPlace } from "@/lib/places";
import { repoPath, useStore } from "@/lib/store";
import { ownAddress, showAddress, useWebAddress } from "@/lib/webPage";
import { IconButton } from "./IconButton";

interface Preview {
  commands: { name: string; command: string; port: number | null }[];
  running: boolean;
  command: string;
  url: string;
  log: string;
}

/** The server's word for "the files as they are". */
const FILES = "files";

/** The project's web page, as its own server gives it. Without an address yet:
 *  what can serve it. The page gets a frame of its own and none of the
 *  window's powers. */
export function WebPage({ repo, checkout }: { repo: string; checkout?: string }) {
  const { data, call, repos } = useStore();
  const place = placeOf(repo, checkout);
  const address = useWebAddress(place);
  const { at } = useShown(repo, checkout);
  const path = repoPath(data[repo], withPlace("/preview", at));
  const [state, setState] = useState<Preview | null>(null);
  const [typed, setTyped] = useState(address);
  const [own, setOwn] = useState("");
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState(0);
  const far = repos.find((r) => r.path === repo)?.alias;
  const follow = useRef(false);

  useEffect(() => setTyped(address), [address]);
  const take = useCallback(
    (next: Preview) => {
      setState(next);
      // What was just started is shown as soon as it answers.
      if (follow.current && next.url) {
        follow.current = false;
        showAddress(place, next.url);
      }
      if (!next.running) follow.current = false;
    },
    [place],
  );
  const waits = !!state?.running && !state.url;
  useEffect(() => {
    if (!path || far) return;
    let live = true;
    const ask = () =>
      call<Preview>(repo, "GET", path)
        .then((next) => live && take(next))
        .catch(() => undefined);
    void ask();
    const timer = waits ? window.setInterval(ask, 700) : 0;
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, [path, far, repo, call, take, waits]);

  const run = async (command: string, port: number | null = null) => {
    if (!path || busy) return;
    setBusy(true);
    follow.current = true;
    try {
      take(await call<Preview>(repo, "POST", path, { command, port }));
    } catch (error) {
      follow.current = false;
      toast.error(message(error));
    } finally {
      setBusy(false);
    }
  };
  const stop = async () => {
    if (!path) return;
    follow.current = false;
    showAddress(place, "");
    await call<Preview>(repo, "DELETE", path)
      .then(setState)
      .catch((error) => toast.error(message(error)));
  };
  const open = () => {
    const url = ownAddress(typed);
    if (!url) return toast.info("Only pages served on this Mac open here, such as localhost:3000");
    if (url === address) setRound((n) => n + 1);
    showAddress(place, url);
  };

  return (
    <div className="web-page">
      <form
        className="web-bar"
        onSubmit={(e) => {
          e.preventDefault();
          open();
        }}
      >
        <IconButton label="Load it again" disabled={!address} onClick={() => setRound((n) => n + 1)}>
          <RotateCw />
        </IconButton>
        <input
          className="web-address"
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          placeholder="localhost:3000"
          aria-label="Address"
          autoComplete="off"
          spellCheck={false}
        />
        {address && (
          <IconButton label="Open in your browser" onClick={() => void backend.openExternal(address)}>
            <ExternalLink />
          </IconButton>
        )}
        {state?.running && (
          <IconButton label={`Stop the server: ${state.command === FILES ? "files" : state.command}`} onClick={() => void stop()}>
            <Square />
          </IconButton>
        )}
      </form>
      {address ? (
        <iframe
          key={`${address}\n${round}`}
          className="web-frame"
          title="The project's web page"
          src={address}
          sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-modals allow-downloads"
        />
      ) : (
        <div className="web-start">
          {far ? (
            <p>This project is on {far}. Pages served there do not open here yet; forward the port with ssh and type its address above.</p>
          ) : waits ? (
            <p role="status">
              <LoaderCircle className="status-spin" /> Waiting for {state!.command} to say where it answers…
            </p>
          ) : (
            <>
              <p>Start the project's server here, or type the address of one that runs already.</p>
              {state?.commands.map((c) => (
                <div className="web-offer" key={c.command}>
                  <span title={c.command}>
                    <code>{c.command}</code>
                    <small>{c.name}</small>
                  </span>
                  <Button size="sm" variant="outline" disabled={busy} onClick={() => void run(c.command, c.port)}>
                    Start
                  </Button>
                </div>
              ))}
              <div className="web-offer">
                <span>The files as they are, with no build</span>
                <Button size="sm" variant="outline" disabled={busy || !state} onClick={() => void run(FILES)}>
                  Start
                </Button>
              </div>
              <form
                className="web-own"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (own.trim()) void run(own);
                }}
              >
                <Input value={own} onChange={(e) => setOwn(e.target.value)} placeholder="Or a command, such as npm run dev" aria-label="Command that serves the page" spellCheck={false} />
                <Button size="sm" variant="outline" type="submit" disabled={busy || !own.trim()}>
                  Start
                </Button>
              </form>
            </>
          )}
          {!far && state?.log && (waits || !state.running) && <pre className="web-log">{state.log}</pre>}
        </div>
      )}
    </div>
  );
}

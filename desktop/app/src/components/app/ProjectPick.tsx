import { Check, ChevronDown, Folder, FolderOpen, FolderPlus, Github, Server } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { Command, CommandGroup, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { byRecency, projectsOnce, type Once } from "@/lib/machines";
import { comingProject, type Place } from "@/lib/newThreads";
import { useStore } from "@/lib/store";
import { GitHubRows, HostStep, NewProjectStep, TypedRows, useFinder } from "./ProjectFinder";

/** What a thread can be about. Only a folder is opened at once: a project of
 *  GitHub's, or a new one, is put on the thread's machine when it is sent. */
export interface ProjectChoice {
  onProject: (project: Once) => void;
  onSlug: (slug: string) => void;
  onFresh: (name: string) => void;
  /** A folder on this Mac, or `alias:/path` on a host. */
  onFolder: (path: string) => void;
  onPickFolder: () => void;
}

const SHOWN = 6;

/** The project a new thread is about, in the bar below it. *to* says so for
 *  one that is not in the app yet. */
export function ProjectPick({
  repo,
  to,
  label,
  title,
  box,
  disabled,
  ...on
}: ProjectChoice & { repo: string; to?: Place; label: ReactNode; title: string; box?: RefObject<HTMLElement | null>; disabled?: boolean }) {
  const [open, setOpen] = useState(false);
  const chose = (what: () => void) => {
    setOpen(false);
    what();
  };
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild disabled={disabled}>
        <button type="button" className="wb-pick" title={title}>
          {to?.fresh ? <FolderPlus /> : <Folder />}
          <span className="wb-label">{label}</span>
          <ChevronDown className="wb-chev" aria-hidden="true" />
        </button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className="wb-projects"
        aria-label="The project it is about"
        onCloseAutoFocus={(e) => {
          if (!box?.current) return;
          e.preventDefault();
          box.current.focus();
        }}
      >
        <Projects
          repo={repo}
          to={to}
          onKeep={() => setOpen(false)}
          onProject={(p) => chose(() => on.onProject(p))}
          onSlug={(slug) => chose(() => on.onSlug(slug))}
          onFresh={(name) => chose(() => on.onFresh(name))}
          onFolder={(path) => chose(() => on.onFolder(path))}
          onPickFolder={() => chose(on.onPickFolder)}
        />
      </PopoverContent>
    </Popover>
  );
}

function Projects({ repo, to, onKeep, onProject, onSlug, onFresh, onFolder, onPickFolder }: ProjectChoice & { repo: string; to?: Place; onKeep: () => void }) {
  const { projects, data, github, setAccountsOpen } = useStore();
  const [input, setInput] = useState("");
  const [step, setStep] = useState<"host" | "fresh" | null>(null);
  // The machine is chosen beside it, before or after.
  const it = useFinder(input, true);
  const { typed, words, folder, names } = it;

  const coming = comingProject(to);
  const once = byRecency(projectsOnce(projects, repo), data);
  const using = (p: Once) => !coming && p.repo.path === repo;
  // The one in use first; the others by when they were last worked on.
  const recent = [...once.filter(using), ...once.filter((p) => !using(p))]
    .filter((p) => p.all.some(names))
    .slice(0, words ? 8 : SHOWN);
  const showComing = !!coming && !words;

  const first = it.first(recent.map((p) => p.repo));
  const [selected, setSelected] = useState("");
  useEffect(() => setSelected(typed ? first : ""), [typed, first]);
  // Back from a step, the line takes the typing again.
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!step) list.current?.querySelector<HTMLInputElement>("[cmdk-input]")?.focus();
  }, [step]);

  if (step === "fresh")
    return (
      <div className="open-project">
        <NewProjectStep
          first={it.fresh}
          says="A new, empty folder that git keeps, made when you send. Nothing is published."
          action="Choose"
          onBack={() => setStep(null)}
          onName={onFresh}
        />
      </div>
    );
  if (step === "host")
    return (
      <div className="open-project">
        <HostStep onBack={() => setStep(null)} onPath={onFolder} />
      </div>
    );
  const known = recent.length > 0 && !folder;
  const typedRows = (
    <TypedRows
      it={it}
      onFolder={() => onFolder(folder)}
      onSlug={onSlug}
      onNew={onFresh}
      goes={(found) => (found.repository.private ? "private, on GitHub" : "on GitHub")}
    />
  );
  return (
    <div className="open-project" ref={list}>
      <Command shouldFilter={false} value={selected} onValueChange={setSelected} loop>
        <CommandInput
          placeholder="Find a project, or paste a GitHub address or a path"
          aria-label="Find a project"
          value={input}
          onValueChange={setInput}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
        />
        <CommandList>
          {!known && typedRows}
          {(known || showComing) && (
            <CommandGroup heading="Recent">
              {showComing && (
                <CommandItem value="coming" onSelect={onKeep}>
                  <Check className="wb-check" data-on="yes" />
                  {to?.fresh ? <FolderPlus /> : <Github />}
                  <span className="op-name">{coming}</span>
                  <span className="op-what">{to?.fresh ? "new" : "not here yet"}</span>
                </CommandItem>
              )}
              {recent.map((p) => (
                <CommandItem key={p.repo.path} value={`repo ${p.repo.path}`} onSelect={() => (using(p) ? onKeep() : onProject(p))}>
                  <Check className="wb-check" data-on={using(p) ? "yes" : "no"} />
                  <Folder />
                  <span className="op-name">{p.repo.name}</span>
                  <span className="op-what">{p.on.join(", ")}</span>
                </CommandItem>
              ))}
            </CommandGroup>
          )}
          {known && typedRows}
          <GitHubRows it={it} onSlug={onSlug} />
          <CommandGroup className="wb-else">
            <CommandItem value="folder" onSelect={onPickFolder}>
              <FolderOpen />
              <span className="op-name">Choose a folder…</span>
              <span className="op-what">on this Mac</span>
            </CommandItem>
            <CommandItem value="host" onSelect={() => setStep("host")}>
              <Server />
              <span className="op-name">A folder on another machine…</span>
              <span className="op-what">over your SSH</span>
            </CommandItem>
            <CommandItem value="fresh" onSelect={() => setStep("fresh")}>
              <FolderPlus />
              <span className="op-name">Start from scratch…</span>
              <span className="op-what">a new, empty project</span>
            </CommandItem>
            {github && !github.signed_in && (
              <CommandItem value="signin" onSelect={() => (onKeep(), setAccountsOpen(true))}>
                <Github />
                <span className="op-name">Sign in to GitHub…</span>
                <span className="op-what">for private projects</span>
              </CommandItem>
            )}
          </CommandGroup>
        </CommandList>
      </Command>
    </div>
  );
}

// A repository's docs and files are one tree, on the right of the window: its folders and files, each doc
// where it is, and the files changed and not committed marked as editors mark
// them. The pages CodeNib writes (the Wiki) belong to the online product.

import { keepFolders, openFolders } from "@/lib/taskSide";
import { ChevronRight, File, FileCode2, FileImage, FileTerminal, FileText, GitBranch, Lock, RefreshCw, Scale, Settings2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { SidebarMenuSubButton, SidebarMenuSubItem } from "@/components/ui/sidebar";
import type { RepoView } from "@/lib/backend";
import { prefetchFile } from "@/lib/fileCache";
import { useStore } from "@/lib/store";
import { usePlaceFiles, useShown } from "@/lib/places";
import { buildTree, lone, parentsOf, type Folder } from "@/lib/tree";
import { KIND_LETTER, useUncommitted } from "@/lib/uncommitted";

const INDENT = 12;
const row = (depth: number) =>
  ({ paddingLeft: 8 + depth * INDENT, "--depth": `${depth * INDENT}px` }) as React.CSSProperties;


/** A file or folder dragged from the tree: dropped on the agent's box, it
 *  goes in as an @ mention. */
export const PATH_TYPE = "application/x-codenib-path";
function dragPath(e: React.DragEvent, path: string) {
  e.dataTransfer.setData(PATH_TYPE, path);
  e.dataTransfer.setData("text/plain", path);
  e.dataTransfer.effectAllowed = "copy";
}

const ICONS: [RegExp, typeof File][] = [
  [/^(licen[cs]e|copying|notice)/i, Scale],
  [/(^|[-.])lock(\.|$)|^go\.sum$/i, Lock],
  [/^\.git/i, GitBranch],
  [/\.(md|mdx|rst|txt|adoc)$/i, FileText],
  [/\.(json|ya?ml|toml|ini|cfg|conf|properties|editorconfig|env)$|^\.|^(makefile|dockerfile)/i, Settings2],
  [/\.(sh|bash|zsh|fish|ps1|bat)$/i, FileTerminal],
  [/\.(png|jpe?g|gif|svg|webp|ico|bmp)$/i, FileImage],
  [/\.(py|pyi|[cm]?[jt]sx?|go|rs|c|cc|cpp|h|hpp|java|kt|swift|rb|php|cs|css|html|sql|lua|scala|vue)$/i, FileCode2],
];

/** What a file is, at a glance down the tree. */
function FileIcon({ name, doc }: { name: string; doc: boolean }) {
  const Icon = doc ? FileText : (ICONS.find(([test]) => test.test(name))?.[1] ?? File);
  return <Icon className="rt-icon" />;
}

/** What the agent of the task in view has looked at and changed. */
export interface Trail {
  read: Set<string>;
  edited: Set<string>;
  /** Where it is at work now. */
  now?: string;
}

export function RepoFiles({ repo, trail, onOpenFile }: {
  repo: RepoView;
  trail?: Trail;
  /** Opens a file beside the task instead of in its place. */
  onOpenFile?: (path: string) => void;
}) {
  const { data, view, go, loadFiles, call } = useStore();
  const d = data[repo.path];
  const isHere = "repo" in view && view.repo === repo.path;
  const shownCheckout = isHere && "checkout" in view ? view.checkout : undefined;
  const currentPage = isHere && view.kind !== "files" && "page" in view ? view.page : null;
  const currentFile = isHere && view.kind === "files" ? view.file : undefined;
  const { at } = useShown(repo.path, shownCheckout);
  const files = usePlaceFiles(repo.path, at);
  const ownFiles = d?.files;
  useEffect(() => {
    if (repo.status === "ready" && d?.info && !ownFiles) void loadFiles(repo.path);
  }, [repo.status, repo.path, d?.info, ownFiles, loadFiles]);

  // What the person changed and has not committed, in the checkout shown.
  const uncommitted = useUncommitted(repo.path, at);
  const gitKind = useMemo(() => new Map((uncommitted?.files ?? []).map((f) => [f.path, f.kind])), [uncommitted]);
  const changedUnder = (folder: string) => [...gitKind.keys()].some((p) => p.startsWith(`${folder}/`));
  const tree = useMemo(() => (files ? buildTree(files) : null), [files]);
  const docByPath = useMemo(() => new Map((d?.tree?.docs ?? []).map((doc) => [doc.path, doc])), [d?.tree?.docs]);
  const docById = useMemo(() => new Map((d?.tree?.docs ?? []).map((doc) => [doc.id, doc])), [d?.tree?.docs]);
  // Docs that are not files of the checkout (the GitHub Wiki's pages).
  const strayDocs = useMemo(() => {
    const paths = new Set((files ?? []).map((f) => f.path));
    const stray = (d?.tree?.docs ?? []).filter((doc) => !paths.has(doc.path));
    // A branch without one of the Wiki source's docs does not list it.
    return files ? stray.filter((doc) => !at || doc.source === "github_wiki") : [];
  }, [files, at, d?.tree?.docs]);
  // Two documents of one name are told apart by the folder they are in.
  const docLabel = useMemo(() => {
    const named = new Map<string, number>();
    const title = (doc: { path: string; title: string }) => (doc.path === "README.md" ? "README" : doc.title);
    for (const doc of d?.tree?.docs ?? []) named.set(title(doc), (named.get(title(doc)) ?? 0) + 1);
    return (doc: { path: string; title: string }) => (
      <>
        <span>{title(doc)}</span>
        {named.get(title(doc))! > 1 && doc.path.includes("/") && (
          <span className="rt-where">{doc.path.slice(0, doc.path.lastIndexOf("/"))}</span>
        )}
      </>
    );
  }, [d?.tree?.docs]);
  const follow = d?.notes?.worktree;
  const changed = new Set(follow?.state === "updating" ? follow.changed ?? [] : []);

  // Open the folders around what is shown, keep what the person opened.
  const [open, setOpen] = useState<Set<string>>(() => openFolders(repo.path));
  useEffect(() => keepFolders(repo.path, open), [repo.path, open]);
  const shownAt = currentFile ?? (currentPage ? docById.get(currentPage)?.path ?? "" : "");
  useEffect(() => {
    if (!shownAt) return;
    setOpen((was) => {
      const need = parentsOf(shownAt);
      if (need.every((f) => was.has(f))) return was;
      return new Set([...was, ...need]);
    });
  }, [shownAt]);
  // The tree opens where the agent works, so the row it is on is in view.
  const worked = trail ? [...trail.edited, ...(trail.now ? [trail.now] : [])].join("\n") : "";
  useEffect(() => {
    const need = worked ? worked.split("\n").flatMap(parentsOf) : [];
    if (need.length) setOpen((was) => (need.every((f) => was.has(f)) ? was : new Set([...was, ...need])));
  }, [worked]);
  const lit = (path: string) =>
    trail?.now === path ? "now" : trail?.edited.has(path) ? "edited" : trail?.read.has(path) ? "read" : undefined;
  const toggle = (path: string) =>
    setOpen((was) => {
      const next = new Set(was);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });

  const openPage = (page: string) => go({ kind: "page", repo: repo.path, page, checkout: shownCheckout });
  const render = (folder: Folder, depth: number): React.ReactNode[] => [
    ...[...folder.folders.values()]
      .sort((a, b) => a.name.localeCompare(b.name))
      .flatMap((outer) => {
        const { name, folder: f } = lone(outer);
        const isOpen = open.has(f.path);
        return [
          <SidebarMenuSubItem key={`d:${f.path}`}>
            <SidebarMenuSubButton
              className="rt-row rt-folder"
              onClick={() => toggle(f.path)}
              style={row(depth)}
              draggable
              onDragStart={(e) => dragPath(e, `${f.path}/`)}
            >
              <ChevronRight className="sb-chev rt-icon" data-open={isOpen ? "yes" : "no"} />
              <span>{name}</span>
              {!isOpen && changedUnder(f.path) && <span className="rt-git-dot" aria-label="Has uncommitted changes" />}
            </SidebarMenuSubButton>
          </SidebarMenuSubItem>,
          ...(isOpen ? render(f, depth + 1) : []),
        ];
      }),
    ...[...folder.files]
      .sort((a, b) => a.name.localeCompare(b.name))
      .flatMap((f) => {
        const doc = docByPath.get(f.path);
        const active = currentFile === f.path || (!!doc && currentPage === doc.id);
        return [
          <SidebarMenuSubItem key={`f:${f.path}`}>
            <SidebarMenuSubButton
              className="rt-row rt-file"
              isActive={active}
              draggable
              onDragStart={(e) => dragPath(e, f.path)}
              title={doc && !at ? `${f.path}: opens as a document` : f.path}
              style={row(depth)}
              onPointerEnter={
                doc || shownCheckout ? undefined : () => prefetchFile(call, repo.path, data[repo.path]?.info?.id, f.path)
              }
              data-trail={lit(f.path)}
              onClick={() =>
                onOpenFile ? onOpenFile(f.path) : doc && !at ? openPage(doc.id) : go({ kind: "files", repo: repo.path, page: currentPage ?? "", file: f.path, checkout: shownCheckout })
              }
            >
              <FileIcon name={f.name} doc={!!doc} />
              <span className={doc ? "" : "mono"}>{f.name}</span>
              {lit(f.path) && (
                <span className="rt-trail" aria-label={{ now: "The agent is here", edited: "Changed by the agent", read: "Read by the agent" }[lit(f.path)!]} />
              )}
              {changed.has(f.path) && <RefreshCw className="rt-changed spin" aria-label="The Wiki is catching up with this file" />}
              {gitKind.has(f.path) && (
                <span className="rt-git" data-kind={gitKind.get(f.path)} title={`${gitKind.get(f.path)}, not committed`}>
                  {KIND_LETTER[gitKind.get(f.path)!]}
                </span>
              )}
            </SidebarMenuSubButton>
          </SidebarMenuSubItem>,
        ];
      }),
  ];

  return (
    <>
      {strayDocs.map((doc) => (
        <SidebarMenuSubItem key={doc.id}>
          <SidebarMenuSubButton className="rt-row" isActive={currentPage === doc.id} onClick={() => openPage(doc.id)} title={doc.path}>
            <FileText className="rt-icon" />
            {docLabel(doc)}
          </SidebarMenuSubButton>
        </SidebarMenuSubItem>
      ))}
      {files && !files.length && !strayDocs.length && <li className="tv-quiet">No files yet.</li>}
      {tree ? (
        render(tree, 0)
      ) : (
        <>
          {/* Until the file list arrives, the docs are listed. */}
          {(d?.tree?.docs ?? []).map((doc) => (
            <SidebarMenuSubItem key={doc.id}>
              <SidebarMenuSubButton className="rt-row" isActive={currentPage === doc.id} onClick={() => openPage(doc.id)} title={doc.path}>
                <FileText className="rt-icon" />
                {docLabel(doc)}
              </SidebarMenuSubButton>
            </SidebarMenuSubItem>
          ))}
        </>
      )}
    </>
  );
}

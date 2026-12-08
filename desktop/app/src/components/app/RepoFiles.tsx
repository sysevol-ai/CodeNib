// A repository in the sidebar is one tree: its folders and files, with each
// Wiki page in the folder whose code it explains and each doc where it is.
// There is no separate Wiki view: a page opens beside the code it is about,
// and a file opens with the pages that cite it.

import { BookOpen, ChevronRight, FileText, RefreshCw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { SidebarMenuSubButton, SidebarMenuSubItem } from "@/components/ui/sidebar";
import type { RepoView } from "@/lib/backend";
import { agentName, flattenPages } from "@/lib/model";
import { stillWriting, useStore } from "@/lib/store";
import { buildTree, pageHomes, parentsOf, type Folder } from "@/lib/tree";
import { useAreas } from "@/lib/useAreas";

const INDENT = 12;

export function RepoFiles({ repo }: { repo: RepoView }) {
  const { data, view, go, loadFiles } = useStore();
  const d = data[repo.path];
  const isHere = "repo" in view && view.repo === repo.path;
  const shownCheckout = isHere && "checkout" in view ? view.checkout : undefined;
  const currentPage = isHere && view.kind !== "files" && "page" in view ? view.page : null;
  const currentFile = isHere && view.kind === "files" ? view.file : undefined;
  const { ofPage } = useAreas(repo.path);

  const files = d?.files;
  useEffect(() => {
    if (repo.status === "ready" && d?.info && !files) void loadFiles(repo.path);
  }, [repo.status, repo.path, d?.info, files, loadFiles]);

  const all = useMemo(() => flattenPages(d?.tree?.pages ?? []), [d?.tree?.pages]);
  const overview = all.find((p) => p.id === "overview");
  // Docs are files of the tree already; generated pages find their folder.
  const pages = useMemo(() => all.filter((p) => p.id !== "overview" && !p.id.startsWith("doc--")), [all]);
  const tree = useMemo(() => (files ? buildTree(files) : null), [files]);
  // A folder page sits in its folder; any other page where most of its code is.
  const homes = useMemo(() => {
    const guessed = files ? pageHomes(files, pages.filter((p) => p.folder == null)) : new Map<string, string>();
    for (const p of pages) if (p.folder != null) guessed.set(p.id, p.folder);
    return guessed;
  }, [files, pages]);
  const docByPath = useMemo(() => new Map((d?.tree?.docs ?? []).map((doc) => [doc.path, doc])), [d?.tree?.docs]);
  const docById = useMemo(() => new Map((d?.tree?.docs ?? []).map((doc) => [doc.id, doc])), [d?.tree?.docs]);
  // Docs that are not files of the checkout (the GitHub Wiki's pages).
  const strayDocs = useMemo(() => {
    const paths = new Set((files ?? []).map((f) => f.path));
    return files ? (d?.tree?.docs ?? []).filter((doc) => !paths.has(doc.path)) : [];
  }, [files, d?.tree?.docs]);
  const follow = d?.notes?.worktree;
  const changed = new Set(follow?.state === "updating" ? follow.changed ?? [] : []);
  const writing = stillWriting(d?.progress) ? d!.progress! : null;

  // Open the folders around what is shown, keep what the person opened.
  const [open, setOpen] = useState<Set<string>>(new Set());
  const shownAt = currentFile ?? (currentPage ? docById.get(currentPage)?.path ?? (homes.get(currentPage) ? `${homes.get(currentPage)}/` : "") : "");
  useEffect(() => {
    if (!shownAt) return;
    setOpen((was) => {
      const need = parentsOf(shownAt.endsWith("/") ? `${shownAt}x` : shownAt);
      if (need.every((f) => was.has(f))) return was;
      return new Set([...was, ...need]);
    });
  }, [shownAt]);
  const toggle = (path: string) =>
    setOpen((was) => {
      const next = new Set(was);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });

  const pagesIn = (folder: string) => pages.filter((p) => !p.file && (homes.get(p.id) ?? "") === folder);
  const pageOf = useMemo(() => new Map(pages.filter((p) => p.file).map((p) => [p.file!, p])), [pages]);
  const pagesUnder = (folder: string) =>
    pages.filter((p) => {
      const home = homes.get(p.id) ?? "";
      return home === folder || home.startsWith(`${folder}/`);
    }).length;

  const openPage = (page: string) => go({ kind: "page", repo: repo.path, page, checkout: shownCheckout });

  const pageRow = (p: { id: string; title: string }, depth: number) => {
    const unwritten = writing && !writing.written.includes(p.id);
    return (
      <SidebarMenuSubItem key={`p:${p.id}`}>
        <SidebarMenuSubButton
          className="rt-row rt-page"
          isActive={currentPage === p.id}
          onClick={() => openPage(p.id)}
          style={{ paddingLeft: 8 + depth * INDENT }}
          data-unwritten={unwritten ? "yes" : undefined}
          title={unwritten ? `Not written yet; ${agentName(repo.writer)} writes it when you open it` : `Wiki page: ${p.title}`}
        >
          <BookOpen className="rt-icon" style={{ color: ofPage(p.id) }} />
          <span>{p.title}</span>
        </SidebarMenuSubButton>
      </SidebarMenuSubItem>
    );
  };

  const render = (folder: Folder, depth: number): React.ReactNode[] => [
    ...pagesIn(folder.path).map((p) => pageRow(p, depth)),
    ...[...folder.folders.values()]
      .sort((a, b) => a.name.localeCompare(b.name))
      .flatMap((f) => {
        const isOpen = open.has(f.path);
        const inside = isOpen ? 0 : pagesUnder(f.path);
        return [
          <SidebarMenuSubItem key={`d:${f.path}`}>
            <SidebarMenuSubButton className="rt-row rt-folder" onClick={() => toggle(f.path)} style={{ paddingLeft: 8 + depth * INDENT }}>
              <ChevronRight className="sb-chev rt-icon" data-open={isOpen ? "yes" : "no"} />
              <span>{f.name}</span>
              {inside > 0 && (
                <span className="rt-count" title={`${inside} Wiki page${inside === 1 ? "" : "s"} inside`}>
                  <BookOpen /> {inside}
                </span>
              )}
            </SidebarMenuSubButton>
          </SidebarMenuSubItem>,
          ...(isOpen ? render(f, depth + 1) : []),
        ];
      }),
    ...[...folder.files]
      .sort((a, b) => a.name.localeCompare(b.name))
      .flatMap((f) => {
        const doc = docByPath.get(f.path);
        const active = doc ? currentPage === doc.id : currentFile === f.path;
        const own = pageOf.get(f.path);
        return [
          ...(own ? [pageRow(own, depth)] : []),
          <SidebarMenuSubItem key={`f:${f.path}`}>
            <SidebarMenuSubButton
              className="rt-row rt-file"
              isActive={active}
              title={doc ? `${f.path}: opens as its Wiki page` : f.path}
              style={{ paddingLeft: 8 + depth * INDENT + 14 }}
              onClick={() =>
                doc ? openPage(doc.id) : go({ kind: "files", repo: repo.path, page: currentPage ?? "", file: f.path, checkout: shownCheckout })
              }
            >
              {doc && <FileText className="rt-icon" />}
              <span className={doc ? "" : "mono"}>{f.name}</span>
              {changed.has(f.path) && <RefreshCw className="rt-changed spin" aria-label="The Wiki is catching up with this file" />}
              {f.cites > 0 && <span className="rt-cites">{f.cites}</span>}
            </SidebarMenuSubButton>
          </SidebarMenuSubItem>,
        ];
      }),
  ];

  return (
    <>
      {writing && (
        <li className="sb-note" aria-live="polite">
          {agentName(repo.writer)} is writing pages · {writing.written.length} of {writing.pages.length}
        </li>
      )}
      {overview && pageRow({ id: overview.id, title: "Overview" }, 0)}
      {strayDocs.map((doc) => (
        <SidebarMenuSubItem key={doc.id}>
          <SidebarMenuSubButton className="rt-row" isActive={currentPage === doc.id} onClick={() => openPage(doc.id)} title={doc.path}>
            <FileText className="rt-icon" />
            <span>{doc.title}</span>
          </SidebarMenuSubButton>
        </SidebarMenuSubItem>
      ))}
      {tree ? (
        render(tree, 0)
      ) : (
        <>
          {/* Until the file list arrives, the pages and docs are listed. */}
          {(d?.tree?.docs ?? []).map((doc) => (
            <SidebarMenuSubItem key={doc.id}>
              <SidebarMenuSubButton className="rt-row" isActive={currentPage === doc.id} onClick={() => openPage(doc.id)}>
                <FileText className="rt-icon" />
                <span>{doc.path === "README.md" ? "README" : doc.title}</span>
              </SidebarMenuSubButton>
            </SidebarMenuSubItem>
          ))}
          {pages.map((p) => pageRow(p, 0))}
        </>
      )}
    </>
  );
}

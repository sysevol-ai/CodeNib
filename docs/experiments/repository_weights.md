# Repository as Weights

Compile a pinned Git revision into four sparse matrices. A shared file axis aligns the views, and a stable row ID identifies each piece of evidence. The compiler publishes all views together in one revision artifact.

| View | Rows | Sparse columns | Provenance |
| --- | --- | --- | --- |
| Text | Windows of up to 24 Python source lines | Token counts | File, Git blob and inclusive lines |
| Symbols | Python class, function and method definitions | Identifier and path token counts | Qualified name, file, Git blob and inclusive lines |
| History | Reachable non-merge commits touching Python paths | Files touched | Commit and touched paths |
| Dependencies | Resolved local Python imports | Importing file (−1) and imported file (+1) | Import span and target file or resolvable target symbol |

Text and symbols have their own feature columns. Each view exports a sparse row-to-file incidence matrix with the same file axis. History and dependency columns use that axis directly. File IDs derive from repository-relative paths. Definition IDs derive from file path and qualified name. Numeric offsets belong to the exported snapshot, and a rename appears as a removal and an addition.

## Use a snapshot

The CLI uses Python 3.10+ and Git. It reads complete commits from the object database, which lets it operate on a checkout with uncommitted changes or a clone without a checked-out tree.

```bash
python -m scripts.repository_weights build /path/to/repo HEAD weights.json.gz \
  --history-limit 250 > build-receipt.json
python -m scripts.repository_weights matrix weights.json.gz dependencies
python -m scripts.repository_weights query weights.json.gz 'RepoManifest'
python -m scripts.repository_weights query weights.json.gz 'RepoManifest' \
  --seed-path codenib/compiler/manifest.py \
  --exclude-path codenib/compiler/manifest.py
python -m scripts.repository_weights read /path/to/repo weights.json.gz ROW_ID
```

The query scores text and symbols and uses their highest-ranked files, or explicit seed files, to traverse imports and co-change memberships. It returns individual view rankings and reciprocal rank fusion. Each fused hit reports its evidence row IDs and the source locations supported by those rows. A commit row provides history evidence without a source span. The reader checks the path’s blob at the pinned revision before opening an anchored span.

## Update a snapshot

```bash
python -m scripts.repository_weights build /path/to/repo NEXT_COMMIT next.json.gz \
  --previous weights.json.gz > update-receipt.json
python -m scripts.repository_weights audit /path/to/repo NEXT_COMMIT \
  --commits 81 --history-limit 64 > audit.json
```

The compiler reparses files whose blobs changed. It re-resolves imports in those files and in unchanged importers of a changed, added or removed module. Commit rows are reused when their commit remains in the selected history. The receipt counts added, removed, replaced and retained rows per view. Pass `--row-delta` to include the affected row IDs. Publication writes a new compressed artifact atomically. Previous artifacts remain available for source reads at earlier revisions.

The audit compares each incrementally compiled artifact against a fresh build of the same revision, including all row coordinates, provenance and compiler facts. This pilot covers Python source and static local imports. Dynamic imports, non-Python symbols and Git rename identity remain outside its scope. The CPU query and CSR export are available independently of the latent-query experiment.

## Verification

On 81 consecutive first-parent updates in Click at
`656c391b60c93f2cb052967f7e9c66a8d678900d`, all 81 incremental artifacts
matched their cold builds. With a 64-commit history window, the median
snapshot contained 63 Python files and the median update reparsed two files.
On the replay host, median compilation was 0.11 s incrementally and 0.40 s
from scratch. This measurement covers the experimental compiler and omits
artifact writing.

At CodeNib revision `5f9fea3030251868f01d3efd39b168fab6544ab6`,
all eight first-parent updates matched their cold builds with the same
history setting. Median compilation was 1.41 s incrementally and 8.11 s from
scratch. A query seeded with `codenib/compiler/manifest.py` also returned
versioned source anchors in the matching caller and test files.

# Repository documents in Wiki generation: a blind comparison (2026-12)

Two ways of using a repository's own documents when CodeNib writes its Wiki
were measured before choosing their defaults. In short: planning the outline
around the documents keeps areas the code-only outline misses, so it is on for
new local Wikis; giving the page writer document sections as evidence made no
measurable difference, so it stays off.

## Setup

- Repositories: `pallets/flask` at `49943b5` (60 documents, 278 links to
  code) and `psf/requests` at `3c7baaa` (17 documents, 86 links), shallow
  clones, BM25 index only (`--preset fast`).
- Model: `anthropic/claude-sonnet-5-5` through LiteLLM, for the outline and
  for every page.
- Pages: `scripts/wiki_doc_evidence_ab.py --max-pages 4`, the four
  non-Overview pages of each outline, each written twice from the same cached
  outline and retrieval: code evidence only, and code plus `D#` document
  sections. Six of the eight pairs had document sections to use; in two the
  area had none, so both versions saw the same evidence.
- Rating: one blind rater per repository (a Claude agent that never saw the
  key), fact-checking at least six claims per version against the source and
  the project's documents, scoring usefulness and intent-and-usage (1 to 5),
  and choosing A, B or a tie, correctness first.

## Results

Document evidence (`wiki_doc_evidence`), on the six comparable pairs:

| | With documents | Code only |
| --- | --- | --- |
| Preferred | 2 | 2 (2 ties) |
| Wrong claims, all eight pairs | 3 of 78 checked | 5 of 90 checked |
| Usefulness, mean | 2.6 | 3.0 |
| Intent and usage, mean | 2.6 | 2.8 |

One failure is specific to document evidence: asked to say when documents
and code disagree, the Flask application page claimed they differ on whether
the request context is still separate; Flask's documents and code agree (it
was merged into the application context in 3.2).

Document-aware outline (`wiki_doc_outline`), compared as outlines:

| Repository | Code-only outline | Document-aware outline |
| --- | --- | --- |
| Requests | request preparation, authentication, cookies, shared support | session lifecycle, request and response models, **transport adapters**, authentication, cookie jars, utilities, test server |
| Flask | application object, templating and JSON, CLI, testing | application and routing, CLI, **configuration**, templating/JSON/sessions, test tooling |

The code-only outline of Requests has no page for `Session` or the transport
adapters, the two things its documents explain first.

## Decision

- `wiki_doc_outline`: on for a local Wiki made from now on; a Wiki already
  written keeps its outline (switching would rewrite every page).
- `wiki_doc_evidence`: off. Before trying it again, the disagreement request
  should require both a `D#` and an `E#` citation for the disagreement.

## Limits

Eight pairs on two Python repositories and one model; one rater per
repository. The outline comparison is of coverage, not of the pages written
from it.

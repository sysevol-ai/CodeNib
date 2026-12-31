# CodeNib landing page

This directory is a static site with no build step.

Run it locally from the repository root:

```bash
python -m http.server 7870 --directory landing
```

`robots.txt` and `sitemap.xml` sit at the document root. Add a new page's
canonical URL to `sitemap.xml`; `test/test_landing_sitemap.py` fails until
every `index.html` here is listed. After deploying, confirm that
`https://codenib.ai/robots.txt` is served as `text/plain`, not as the homepage.

Deploy `landing/` as the document root for `codenib.ai`. It has two pages
that lead:

- `/` (`index.html`) is the Mac app's page: what the app is, the app's
  window to try, why a line is there, and the download. The window is drawn
  in the page (`assets/home/window.css` and `window.js`) in the app's own
  colours, icons (lucide) and faces (IBM Plex, subset in `assets/fonts/plex/`).
  Its four scenes and the editor in "Ask any line" repeat what screenshots of
  recorded Claude Code runs on a small project showed, word for word; a line
  the screenshot cut off is cut off here too. The tour plays once the window
  is on screen, stops when the visitor uses it, and stays still under reduced
  motion; its controls answer as the app's do (`desktop/app/src/components/
  app/AskCard.tsx`, `ReviewView.tsx`, `CrewView.tsx`). Download links go to
  the list of "CodeNib for macOS" releases, so they do not age. A link to one
  of the Wiki's old sections on this page (`/#requests-auth`,
  `/#example-source` and the others in the script in its head) is sent on to
  `/wiki/`; `test/test_landing_home.py` keeps that list equal to the Wiki
  page's sections. `assets/ade/card.png` is its 1600x840 sharing image.
- `/wiki/` (`wiki/index.html`) is the Wiki's page, the homepage until the app
  took that place. The homepage, its header and its footer link to it.

Every page's header links the Wiki page, the blog, the docs and GitHub; the
homepage's also has the download, and the Wiki page's a way back to the app.
Everything below this point, up to "Static routes", is about the Wiki page.

The Wiki page leads with the same interactive Requests example as the Wiki
homepage: a question,
an explanation, four steps and clickable source. The marketing page offers
three questions about authentication, request flow and caller impact, all
bounded to that selected path. Its four source excerpts and three recorded
call sites are bundled with the site; exploring it
makes no request to the live Wiki service or a model. Visiting a Wiki is an
explicit link. The repository form needs the matching Wiki frontend's `?repo=`
resolver; deploy that frontend before publishing the new marketing form.

When changing the shared example component, build the Wiki frontend with
`cd web && npm run build` from the same commit and deploy its `dist/` alongside
the static homepage. Preserve the hosted `runtime-config.js`. After publishing,
verify both example fragment links, the source controls and the repository
handoff on desktop and mobile, as well as the real page title and asset content
types described below. Record live acceptance in the first-visit milestone in
`docs/adoption_roadmap.md`; a merged PR alone does not confirm publication.

Keep the reading order: try the example, explore a public repository, connect
a local coding agent, then inspect technical evidence and documentation. The
repository entry must keep OpenRouter funding and the spending limit visible
next to the form; hosted file/chunk limits and the in-flight call caveat sit one
click away in its `<details>`. Task choices sit directly above the example at
every width, and the example stays above the repository form. `/wiki/#example-source`
and `/wiki/#requests-auth` both reach the example. Local Agent setup makes no CodeNib
model call; the user's agent still uses its own model.

Sections share one content edge but not one layout: a split hero, a full-width
example on a darker well, a narrow repository form, a full-width terminal, the
ContextBench band one step brighter than the page, and a language strip. Keep that
variation when adding a section. Left-column content follows its text directly;
do not push it down with `margin-top: auto` or `justify-content: space-between`.

Both pages and the blog stay in one dark family: surfaces step in brightness
and nothing inverts. Blog figures are SVGs with their own colors, so run new ones
through `python scripts/blog_figure_theme.py landing/assets/blogs/NEW.svg`.

The ContextBench band describes a research agent that searches with glob, grep
and reads and has no graph expansion. Keep that sentence with the ranking and the
date, and keep the ranking out of the hero: it was not earned by the Wiki.

The ContextBench band is two numbers, one sentence and a link; the article has the
diagram and the method.

The thread context section sits between the agent terminal and the ContextBench
band. Its panel quotes real `codenib threads` output for one public pull request;
when refreshing it, copy lines from the command's output and mark cuts with `[…]`.
Its figures come from `docs/threads.md`. Keep the "Preview" label and the sentence
that it does not make answers better while that page says so.

The language strip between the `CODENIB_LANGUAGE_STRIP` markers is generated from
the language registry, with icons from `assets/languages/` (see its `LICENSE.txt`).
It moves for more than five seconds, so keep its pause control, and keep it static
for reduced motion. A new language needs an icon and a hover color in
`scripts/language_capability_matrix.py`. To refresh it:

```bash
python scripts/language_capability_matrix.py --write-landing landing/wiki/index.html
```

The example is one selected call path, not a runtime trace or a whole-repository
architecture. `assets/explore/requests.js` records the full source commit,
index projection endpoint, excerpt ranges and SHA-256 values. To verify it
against the same prepared Requests index, without generating any prose:

```bash
python scripts/build_first_visit_example.py --api-base http://127.0.0.1:8001 --check
node scripts/highlight_first_visit_example.mjs --check
node scripts/render_first_visit_share.mjs
```

Remove `--check` only when deliberately updating the evidence. Review the
commit, selected symbols, graph anchors and ranges together. Source excerpts
are from Requests under Apache-2.0; its pinned license URL is in the artifact.
After changing excerpts, regenerate their syntax asset with
`node scripts/highlight_first_visit_example.mjs` using the installed Web
dependencies. It uses the Wiki's existing highlight.js Python grammar, preserves
the excerpt text, and adds no browser dependency or network request. The source
pane keeps its height across selections; long code scrolls inside the pane.
The renderer produces the real example's 1200×630 homepage sharing image.
Repository-specific social images remain a separate task.

Provider-free desktop/mobile, keyboard, routing, sharing and event checks:

```bash
node web/first_visit_verify.mjs http://127.0.0.1:3012 http://127.0.0.1:7882
```

For the Wiki page's task choices, source selection, alignment, repository
handoff, legacy anchors, no-JavaScript fallback and opt-in event behavior, and
the homepage's download, Wiki links, images and widths:

```bash
node web/landing_verify.mjs http://127.0.0.1:7870 /tmp/codenib-landing
```

For opening and refreshing the actual Wiki page while the example's style
dependency is delayed or fails:

```bash
node web/landing_loading_verify.mjs
node web/landing_loading_verify.mjs https://codenib.ai /tmp/codenib-landing-live
```

The first command starts its own local static server. The regression samples
painted frames at desktop/mobile widths and keeps a readable Wiki link when
the example cannot load. Shared styles live in `repo-explorer-styles.js` and
are installed synchronously with the shadow markup; do not replace them with
an external shadow stylesheet that can expose raw code before it loads.

For the Wiki reading column and shared map's first paint, including delayed,
unavailable and failed visual responses while opening and refreshing:

```bash
npm --prefix web run build
node web/reading_layout_verify.mjs
```

The verifier starts its own local preview and intercepts every API request with
fixtures. It uses no repository, model credentials or Wiki database. Keep the
reading column fixed from the loading state onward; render prose with its
leading visual and measure responsive maps before their first paint.

For first-party funnel counts, explicitly enable both
`CODENIB_EXPERIENCE_EVENTS=1` on the API and `experienceEvents: true` in the
hosted Wiki's `runtime-config.js`. Static Wiki exports never enable collection.
The marketing host may separately proxy `/api/experience-events` to this API
and set `<meta name="codenib-experience-endpoint" content="/api/experience-events">`.
Without that opt-in, neither site sends analytics. Do Not Track and Global
Privacy Control suppress collection. Keep deployment settings outside source
defaults; retain ordinary service logs according to the operator's policy.

The payload contains only a fixed event name, `landing`/`wiki`, and a random
tab-session identifier. A `page_view` may also carry one arrival class:
`search`, `social`, `github`, `other`, or `wiki_link`. The browser derives the
class from the referrer's host and sends only the class. `wiki_link` means the
visitor followed a published Wiki's "Generated by CodeNib" link, which opens
`https://codenib.ai/?ref=wiki&repo=<owner/name>`. Only the landing pages then
add that Wiki's public repository name, and their scripts remove both
parameters from the address bar as soon as they start. Both pages carry the
endpoint meta tag when the host opts in. No cookies, URLs,
referrers, input, source, prompts or keys are sent. Events are deduplicated
per tab session; the collector accepts at most 120 events per minute per
worker. This is an intentionally small first-party baseline, not an analytics
platform. To count observed steps, arrivals and the Wikis that sent visitors
from service logs:

```bash
journalctl --user -u codenib-demo-backend --since today --no-pager \
  | python scripts/summarize_experience.py
```

Use source inspection (`example_source_open` / `example_github_open`) followed
by `repository_submit` or `agent_setup_open` as the marketing funnel. The log
summary reports both `source_inspection` cohorts using each tab's first event
positions, and counts the next step only when it appears later in the service
log. Viewing the hero or switching its question does not count as inspecting
source. Do not use the primary button's click count alone to claim activation.

Report counts and the observation window before interpreting ratios. These
are partial tab-session observations, not unique people: origins have separate
sessions, privacy controls and blocked requests omit visits, and reopening a
saved Wiki can produce a read without a generation event. A ready first chapter
is a browser observation, not proof of a successful coding-agent query.

The agent figure shows a real change to Requests and the guard's report on it.
`assets/demos/guard-requests.json` records the diff, the tests and call paths
that the Stop hook sent the agent, and both test runs;
`test/test_landing_guard_figure.py` keeps the figure's tests, call chain and
numbers equal to that record. The whole list is in the page;
`assets/demos/guard-figure.js` only draws the lines and reveals what is already
there, and does nothing for reduced motion.

The thread figure is one recorded run: Claude Code taking over a Caddy pull
request, with `gh` and with the `codenib threads` context.
`assets/demos/thread-caddy-8024.json` has every turn's tokens and calls, and
says how it was recorded; the same test keeps the figure equal to it.
`assets/demos/thread-read.js` draws the points. Keep the savings measured over
many tasks next to the figure: one run is not a result.

The README and docs still use the rendered video. With the Web dev dependencies,
Playwright Chromium and ffmpeg installed, regenerate the GIF, WebM, MP4 and poster
with `node scripts/render_agent_demo.mjs` from the repository root.

## Static routes

The site uses real directory indexes for nested routes:

- `/` is `landing/index.html`;
- `/wiki/` is `landing/wiki/index.html`;
- `/blogs/` is `landing/blogs/index.html`;
- `/blogs/jev-model-grep-reranking/` compares Jev and Qwen rerankers on
  BM25 and model-planned grep candidates;
- `/blogs/local-code-intelligence-dgx-spark/` is the reproducible local
  deployment reference;
- `/blogs/thread-context-for-coding-agents/` explains how `codenib threads`
  chooses what an agent reads;
- each article lives at `landing/blogs/<slug>/index.html`.

Nested pages should reference shared assets from `/assets/...` so the same URL
works at every route depth.

Unknown paths get `landing/404.html` with a `404` status. That needs the web
server to serve it; in the local Caddy configuration the landing site's block is:

```
handle {
	try_files {path} {path}/index.html
	file_server
}
handle_errors {
	@missing expression {err.status_code} == 404
	handle @missing {
		rewrite * /404.html
		file_server {
			status 404
		}
	}
}
```

A server still configured to fall back to the homepage answers `200` for every
path, so a `200` alone does not prove that a new route or asset exists. Check
the page title, the asset content type and the missing-page status as part of
deployment verification:

```bash
curl -s https://codenib.ai/blogs/ | grep '<title>CodeNib Blog'
curl -sI https://codenib.ai/assets/blogs/fact-query-index-fact-batch.png \
  | grep -i 'content-type: image/png'
curl -s -o /dev/null -w '%{http_code}\n' https://codenib.ai/no-such-page  # 404
```

## Publishing an article

Public blog posts, summaries, figure labels, and accessibility metadata are
written in English, matching the rest of the site.

Markdown under `codenib/blogs/` is a repository research record. It is not
automatically rendered or published to `codenib.ai`; the MkDocs workflow
publishes the separate `docs.codenib.ai` site.

To publish a blog post, add `landing/blogs/<slug>/index.html`, add its row to
`landing/blogs/index.html` in newest-first order, and copy its public images
into `landing/assets/blogs/`. A row is the title, two sentences on what the
post found, and on the right the one number the post stands on with a line
saying what was measured and on what. Take the number from the article.
Follow the existing article template for the canonical URL, language,
publication date, social metadata, and JSON-LD.
Benchmark articles should explain the measured mechanism: what each role
receives, how it chooses its next action, and what reaches the next role.
Distinguish search-only coverage from repair outcomes, and fixed role routing
from dynamic model selection. Tie the explanation to the executed policy and
separate design rationale from gains established by a controlled comparison.
Use public documentation URLs and pinned source links; do not link directly
to documents excluded from the public documentation site.

Every article draws its figures in the page from a record of real values, so
a reader can point at a mark and read what it stands for. The page itself is
`assets/blogs/post.css` and `assets/blogs/post.js`: the reading column, the
contents rail, margin notes, the band of results, figure cards, and the chart
helpers `bars` and `dots`. Each article adds `assets/blogs/<slug>.js` (and a
`.css` only for rules of its own), which draws from `assets/blogs/<slug>.json`.
A script under `scripts/` writes each record from the repository's recorded
results, and a test keeps the record equal to that output and the numbers
written in the page equal to the record:

| Article | Record built by | Test |
| --- | --- | --- |
| Thread context | `build_thread_article_data.py` | `test_thread_article_data.py` |
| ContextBench | `build_contextbench_post_data.py` | `test_contextbench_post_data.py` |
| Jev reranking | `build_jev_post_data.py` | `test_jev_post_data.py` |
| DGX Spark | `build_dgx_post_data.py` | `test_dgx_post_data.py` |
| CodeGraph architecture | `build_codegraph_post_data.py` | `test_codegraph_post_data.py` |
| Always-on agent | `build_agent_memory_post_data.py` | `test_agent_memory_post_data.py` |

The text reads without the figures: a figure whose record does not load says
so. A sharing image is a PNG at 1600x840. `scripts/render_contextbench_blog_figures.py`,
`scripts/render_blog_pipeline_figures.py` and `scripts/render_threads_blog_figure.py`
draw the SVGs the older sharing images were rendered from, with
`node scripts/render_svg_png.mjs <in.svg> <out.png>`; the always-on agent's
image is its results figure captured from the page.

Draw a figure as one surface: stages or columns side by side, divided by a
hairline or joined by an arrow, with notes under a rule. Do not put a box
inside a box or a label line above the title. Keep one meaning per colour
within an article, and say what the colours mean where the first figure
appears. The rules every public figure follows, the README's included, are
in [`AGENTS.md`](../AGENTS.md#figures-and-images).

Serve `landing/` locally and check the index link, article title, images,
internal anchors, tables, and desktop/mobile layout. Run `mkdocs build --strict`
and `python scripts/check_public_docs.py` for the documentation boundary.
After deployment, verify the article's actual title and asset content types
on `codenib.ai`; a merged Markdown file or a successful MkDocs deployment
does not confirm blog publication.

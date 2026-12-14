# Joint navigation lab

This checkout-only study measures the marginal value of joining source declarations, compiler references and inferred Python calls. It also checks when an explicit qualified-name lookup can bypass the existing CodeNib BM25 and CodeRankEmbed executor. It does not change a service, CLI, manifest, compiler, provider or index file format.

The operator chooses an already verified Python source snapshot. Each declaration has an identity with relative path and qualified name. Duplicate identities cannot be resolved by the fast path. Integer row IDs are local to a projection. Build a forward and reverse list of ranked candidate IDs from the same pairs. File fingerprints permit reuse of local syntax only. Every graph rebuild and every global join remains mandatory in this prototype. In an application a retained, version-checked source binding must supply the receipt and reject a changed tree. A receipt passed to the pure benchmark function cannot establish freshness on its own.

## Experimental boundary

Read [the initial protocol](protocol.md), [the next cohort](followup.md) and [the callback check](callbacks.md) before using results. The four variants are cumulative research decisions. Compare each on its own frozen split.

* V1 adds bounded leaf matches and site corroboration to the derived graph. It can introduce wrong owners.
* V2 narrows dispatch via uniquely bound class and instance fields. Alias resolution and inheritance are approximations. Unknown values, monkey-patching and Python's full resolution order are outside its scope.
* V3 takes the maximum of complementary signals for one pair, then adds class-valued constructors and locally assigned callbacks.
* V4 joins invoked formal slots with supplied callable identities. A transfer through an unknown container or a dynamic receiver may be missed. A possible invocation is a navigation hint. The original V3 cohort is retrospective for V4.

The public graph skills preserve all of their existing behavior. The experimental callable controls filter to definitions bound by file, name and line. Guardian's ImpactGraph is used for its full derived candidate set. The composed baseline orders typed calls ahead of constructors, other references and indirect candidates. This is a deliberately strong local composition, separate from the shipped skill ranking. Unmapped trace events and recursion are reported separately. The matched pair set cannot assess every unexecuted but valid relationship.

## Run offline

Use CPython 3.11 with the CodeNib CPU dependencies, the installed subject packages, Pyrefly 1.4.0 and a local copy of the pinned CodeRankEmbed snapshot. The model wrapper follows CodeNib's trust policy for revision 3c4b60807d71f79b43f3c4363786d9493691f8b1. These commands execute installed packages on local synthetic inputs. Use a trusted environment. The exercises do not contact inference services or send HTTP requests. The two implementation roots below must be separate checkouts of main 5f9fea30 and PR head 48211f6a. Start in the research checkout. Replace MAIN and FAST with the two absolute checkout paths.

```bash
study=$PWD/scripts/profiling
base=$(mktemp -d)
cd "$base" || exit 1
export PYTHONHASHSEED=0 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=5 MKL_NUM_THREADS=5
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 TOKENIZERS_PARALLELISM=false
export CODENIB_PYTHON_GRAPH_PROVIDER=pyrefly RAYON_NUM_THREADS=4
export PYTHONPATH="$study:$MAIN"
python -B -m joint_navigation.fixtures study
python -B -m joint_navigation.native_search study main
export PYTHONPATH="$study:$FAST"
python -B -m joint_navigation.native_search study accelerated
python -B -m joint_navigation.native_search study paired --repeats 4
python -B -m joint_navigation.measure study
python -B -m joint_navigation.summarize study
```

The fixtures command creates a new tree. Only use the experiment's private copies with the measurement command. The edit check writes a temporary Python module and changes a method there. The normal CodeNib graph build uses a temporary output directory. No graph, embedding vectors or source copies belong in the result bundle.

The `runs` directory holds inputs, per-query IDs, outcome digests, timing samples and matched call pairs. The summary module only needs the Python standard library and those result files. It writes `summary.json`. The construction fields `join_ms` and `projection_bytes` refer to the last projection built on that split (V2 on dev and held, V4 on extra and check). On extra the frozen ranking under evaluation is V3. Use the V3 query timings in `scores` for that comparison. Reproducing the results requires matching the contents of the installed Python sources. Package versions alone are insufficient. Repeated traces may vary in event counts. Compare distinct pairs, visits and source identities before comparing ranks.

For definitions require the full set of targets in one or two slots. Direct lookup returns declared source spans with different score and formatting conventions from repository search. For behavior require at least one observed callable in ten slots. Timing of paired queries includes live embedding on fallback. The lookup route is intentionally narrow and only recognizes the two explicit English question forms. An exact qualified-name map has the same ceiling. General language understanding and production readiness cannot be inferred here.

## Cross-file follow-up

See [the second-cycle findings](cross_findings.md), [the eight-package protocol](cross_file.md) and [the final six-package check](refill.md). This follow-up uses only the Python graph path in the research checkout based on main 5f9fea30. No model or acceleration branch is needed. Use CPython 3.11.5, Pyrefly 1.4.0, CodeNib's graph dependencies and an isolated environment with the following subjects. Each exercise runs in its own Python process on the **installed** package. Only run these trusted fixtures. Use the same offline environment and thread limits as above.

* First group used Jinja2 3.1.6, Werkzeug 2.2.3, httpx 0.28.1, tomlkit 0.11.1, rich 14.0.0, packaging 25.0, tinycss2 1.2.1 and tenacity 9.1.2.
* Final group used starlette 0.46.2, urllib3 2.4.0, itsdangerous 2.0.1, Babel 2.11.0, chardet 5.2.0 and Flask 2.2.2.

Start from the repository root with the pinned Pyrefly on PATH or set CODENIB_PYREFLY to its absolute path.

```bash
export PYTHONPATH="$PWD/scripts/profiling:$PWD"
export CODENIB_PYTHON_GRAPH_PROVIDER=pyrefly PYTHONHASHSEED=0
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=5 MKL_NUM_THREADS=5 RAYON_NUM_THREADS=4
lab=$(mktemp -d)
cd "$lab" || exit 1
python -B -m joint_navigation.cross_cases study
python -B -m joint_navigation.cross_bench study
python -BS -m joint_navigation.cross_report study
python -B -m joint_navigation.cross_cases fresh --fresh
python -B -m joint_navigation.cross_bench fresh --complete
python -BS -m joint_navigation.cross_report fresh --complete
```

The report reads only the runs directory and writes cross-summary.json. Each per-package file retains candidate counts, first and second exercise provenance, timings or ranks. The report validates both directions of each target set. To run V7 retrospectively on the first group, capture it in a fresh output directory and pass `--complete jinja2 werkzeug httpx tomlkit rich packaging tinycss2 tenacity` to cross_bench after that directory. Report this run separately. Never overwrite an independent result with a retrospective one.

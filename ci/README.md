# pipeline

```
go / rust preprocessors -> one source DAG (Merkle key per object) -> Planner (affected objects)
  -> one preprocessor per test kind -> weighted stack, closed by its header -> runners -> evaluator -> node
  -> CI root (CIC_Relay pkg/cidag), recomputable with `cidag verify` without running anything
```

| Mode | Trigger | Base |
|---|---|---|
| full | started by hand | none |
| release | push of a `v*` tag | no test runs: `release.yml` checks what already ran (see Release) |
| commit (`commit.yml`, advisory) | push to any branch but `main` | nearest ancestor with a successful commit or main run |
| main | push to `main` (a merged pull request) | none: full, or taken over from the gate (see below) |
| pr (`gate.yml`) | pull request into `main`, through `signal.yml` (also fuzzes) | head of `main` |
| nightly | schedule on `main` | last successful nightly |

A run is full when no ancestor of the base has a successful run, `.github` / `ci` changed, or a file changed that the graph does not cover and is
not a document (a harness, a fuzz target, a build script). Changed `testdata` or manifests affect every object.

Stacks: `unit-go`, `unit-rust`, `mutation-go`, `mutation-rust`, `differential`, `fuzz-go`, `fuzz-rust`. All preprocessors and the evaluator
run every time; an empty stack is true. Heaviest items come first; the take mode is `single`, `fixed` (dealt, no coordination) or `batch`
(claimed through create-only git refs, shrinking chunks). A runner claims ahead of its executors.

## The gate of a pull request

`signal.yml` runs on `pull_request` and does nothing. Its start triggers `gate.yml` of `main` (`workflow_run`; by hand:
`gh workflow run gate.yml --ref main -f pr=N`). The workflow and `ci/` are those of `main`, the commit of the pull request is checked out
apart in `subject/` and is only tested. No job has a write token and nothing is cached, so the chunks are dealt to the runners instead of
claimed. The differential dumpers are those of `main`.

The verdict is the check `gate` of a GitHub App on the pull request's commit, the only one the ruleset accepts. The App's client id is the
repository variable `GATE_APP_CLIENT_ID`, its key the secret `GATE_APP_KEY` of the environment `gate`, which only `main` may use. Only the
jobs `check` and `conclude` see the key; they run nothing of the pull request. Without the variable the gate runs and reports no check.

A change of `ci/` or `.github` does not judge itself: the gate runs full with the CI of `main`, runs the fault cases against the changed
pipeline, and runs its self-test in the `candidate` job.

Known limit: the tree under test runs code in the runner jobs (and in the planner, through the build of the Rust index). It can lie about
its own results; it cannot change the CI, write to the repository or speak for another runner.

Mutation tests are selected by the DAG: the mutants of an object run with the tests that reach it (all tests when the DAG knows none).
A mutant that survives them is measured again with every test, so a missing edge costs time, not a wrong verdict.

`faults` is the negative test of the pipeline itself (`faults.py`): on every full run it puts known faults into a copy of the tree and
wants the right stack false (and altered results, bundle and stack detected). On other runs its stack is empty.

Root: one node per stack (test definition digest, environment digest, true/false) and a `run` node with the commit. Object counts, runner
counts and selection are not part of it. The root shows that the data is consistent, **not** that anything ran: it is not signed yet.

Weights: the first time an item is estimated; the root job records the measured seconds of the successful items (per mutant for
mutation) in `weights.json`, kept in the Actions cache and used by the next preprocessors. The weights order the stack and size the
runner count; they are no part of the root.

Components at pinned commits (`.github/actions/components`): graph extractors and `merkle.py` from cic-primitive-forms; the mutation
executors and `cidag` from CIC_Relay.

Not there yet: leases and reclaim (a dead runner makes its node false), reuse of earlier results
as objects (a diff run trusts the base's successful run), signing of the root.

Manual start needs the workflow on the default branch; until then a first push to a feature branch runs full.

## Feedback on a commit

`commit.yml` says what a push broke: the affected stacks (no fault cases, fuzzing only of what the change reaches), the quality gates, line coverage and the changed lines no test runs, surviving mutants with file and line. It is advisory: nothing
requires it and no other run takes it as evidence.

Before a commit, on the working tree as it is:

```
python3 ci/feedback.py setup    # once: pinned components and tools into ~/.cache/forms-mini-ci
python3 ci/feedback.py local
```

A stack whose tool is not installed is reported `not run`, never as passed. No git hook is installed.

## Quality gates

Four more stacks, judged like the tests (`quality.py`):

| stack | items | runs |
|---|---|---|
| `lint` | gofmt, go vet, staticcheck, deadcode, rustfmt, clippy | always |
| `coverage` | statement / line coverage per language, branch coverage with the Forms tools and gate | always |
| `seeded` | the Forms seeded defects of the canonical bytes: the tests must build and fail | those of the changed files; all when everything runs |
| `supply` | govulncheck, cargo-deny (`ci/deny.toml`) | when a manifest changed, on full and nightly runs |

Coverage must be strictly above 90 %. A value below `ci/coverage-baseline.json` is a warning in the report and in the evaluator's table,
not a failure: what is covered but not checked is caught by the mutation gate. Thresholds and the dependency policy are those of the CI
that judges. Each gate has a fault case that turns it red; for `supply` the case bans a crate, which shows that the tool's
refusal arrives, not that an advisory would be found.

## Completeness and the extractors

The planner runs where code of the tree under test runs, so the evaluator does not take its stacks on trust (`completeness.py`): from
the base it establishes the scope itself and lists, without the graph, what must at least be there - on a full run every test function,
mutant and item; on a diff the test functions and mutants of the changed lines and what follows from the changed files. Anything
missing makes the `completeness` node false. A tree with a `build.rs` or `.cargo/` is refused: listing its mutants would run it.

A pull request or nightly run narrows only with extractors that pass the probes of cic-primitive-forms (`qualify.py`,
`qualify_rust.py`); otherwise it runs full. Commit feedback and the local command skip the probes: they are advisory.



## Nightly

A nightly narrows the tests to the change since the last successful nightly, and runs the slow checks whole: every seeded defect and
fault case, every fuzz target for ten minutes (two shards of five) with the corpus kept between nights, fresh advisory databases, and a second mutation
engine (`go-mutesting`, stack `mutesting`) whose survivors fail the run unless listed in `ci/equivalent-mutants.json` with a reason.
By hand: `gh workflow run pipeline.yml -f mode=nightly`.

## Taking over the gate's verdict

A merge to `main` runs nothing when the merged tree is bit for bit the tree the gate judged, the merge did not change the CI, and the
latest `gate` check on the pull request head was written by the gate App with success (`inherit.py`). The gate runs the CI of `main`, so
a merge that changes the CI always runs full: the new CI has not run yet. This needs the ruleset's "up to date" requirement, else the two
trees differ and the pipeline simply runs. An inherited run has no CI root and scanned nothing, so it is no evidence for a release:
`gh workflow run pipeline.yml --ref main` first. Long fuzzing and the fault cases then run in the nightly and in releases, not per merge.

## Release

A `v*` tag runs no test (`release.yml`, `release.py`). It releases a commit only when all of this holds: it is on `main`; a full run of
exactly this commit on `main` succeeded, its CI root is complete, all true, recomputes with `cidag` and carries GitHub's attestation
from `pipeline.yml`; the same manifests were scanned within 24 hours; no input broke a fuzz target on this commit or in the last
nightly. To ask before tagging: `gh workflow run release.yml -f commit=<sha>`. The CI root artifact is kept 90 days, so an older commit
cannot be released.


Measured times and what was not shown: [RESULTS.md](RESULTS.md).

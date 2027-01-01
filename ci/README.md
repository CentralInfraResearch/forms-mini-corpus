# pipeline

```
go / rust preprocessors -> one source DAG (Merkle key per object) -> Planner (affected objects)
  -> one preprocessor per test kind -> weighted stack, closed by its header -> runners -> evaluator -> node
  -> CI root (CIC_Relay pkg/cidag), recomputable with `cidag verify` without running anything
```

| Mode | Trigger | Base |
|---|---|---|
| full | started by hand | none |
| release | push of a `v*` tag | none: always full |
| commit | push to `feature/**` | previous commit |
| main | push to `main` (a merged pull request) | none: always full |
| pr (`gate.yml`) | pull request into `main` (also fuzzes) | head of `main` |
| nightly | schedule on `main` | last successful nightly |

A run is full when no ancestor of the base has a successful run, `.github` / `ci` changed, or a file changed that the graph does not cover and is
not a document (a harness, a fuzz target, a build script). Changed `testdata` or manifests affect every object.

Stacks: `unit-go`, `unit-rust`, `mutation-go`, `mutation-rust`, `differential`, `fuzz-go`, `fuzz-rust`. All preprocessors and the evaluator
run every time; an empty stack is true. Heaviest items come first; the take mode is `single`, `fixed` (dealt, no coordination) or `batch`
(claimed through create-only git refs, shrinking chunks). A runner claims ahead of its executors.

## The gate of a pull request

`gate.yml` runs on `pull_request_target`: the workflow and `ci/` are those of `main`, the commit of the pull request is checked out apart
in `subject/` and is only tested. No job of the gate has a write token, so the chunks are dealt to the runners instead of claimed. The
differential dumpers are those of `main`. The one required check is `gate`.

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

Every push to `feature/**` is measured against the previous commit that has a successful run.

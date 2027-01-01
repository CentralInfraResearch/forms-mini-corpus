# What the pipeline was measured to do (2027-01-01)

GitHub-hosted `ubuntu-latest` runners, wall time from the run's start to its end. Small samples: read them as orders of magnitude, not
as guarantees. The corpus is small (79 objects); the times will not carry over to a large repository.

## Times

| run | scope | measured | samples | target |
|---|---|---|---|---|
| commit feedback (`commit.yml`) | code-only change, diff | 3.6 min | 1 | - |
| commit feedback | CI changed, everything affected | 3.4 - 3.9 min | 6 | - |
| pull request gate | code-only change, diff (4 of 79 objects) | 5.1 min | 1 (#16) | < 6 min |
| pull request gate | full (CI changed), with the fault cases | 5.6 - 9.6 min | 5 | < 6 min: not met |
| main | full, with the fault cases | 5.9 - 7.0 min | 5 | - |
| nightly (by hand) | 10 min per fuzz target in two shards | 9.5 min | 1 | - |
| release check | accepted / refused | 27 s / 22 s | 1 / 1 | < 1 min |

The longest job of a full run is a fault case stack (3 - 6 min); of a code-only gate it is the planner (2 min, the extractor probes
included) followed by fuzzing (30 s per target and its build). The gate reads no cache, so its stacks are cut by estimates.

## What blocks what

| where | runs | blocks |
|---|---|---|
| commit | affected tests, quality gates | nothing (advisory) |
| pull request | affected tests, all fuzz targets 30 s; everything when the CI changed or an extractor is not qualified | the merge |
| main | everything | evidence for a release |
| nightly | affected tests since the last nightly; every seeded defect, fault case and fuzz target (10 min); second mutation engine | a release (fuzz findings) |
| release (`v*` tag) | no test: five conditions on what already ran | the release |

## Found while building it

- `""` and `"-"` as number tokens were tested in neither language; the second mutation engine found it.
- A runner held a second long item while another was idle; the fuzz stacks showed it.
- A fault case assumed seven Go tests, so the previous gate refused a pull request that added one.

## Not shown

- A scheduled (cron) nightly: none had run when this was written. Reuse of the kept fuzz corpus.
- A real `v*` tag; a release refused for a stale scan or an open fuzz finding (self-tests only).
- A pull request from a fork, and one that deletes `signal.yml`.
- A second mutation engine for Rust.
- That an advisory is found: the `supply` fault case bans a crate.

## Before this goes to a production repository

A separate GitHub App per trust domain; a branch or tag rule for `v*`; a longer retention of the CI root than the 90 days of an
artifact, if older commits must stay releasable.

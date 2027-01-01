# forms-mini-corpus

A small Rust/Go slice of [cic-primitive-forms](https://github.com/CentralInfraCore/cic-primitive-forms) for fast experiments with proof
planning and mutation-test narrowing. Research material, not a product.

Two groups of peer modules, each checked against vectors both languages share:

| Group | Modules | Vectors |
|---|---|---|
| canonical bytes | `node`, `canonical` | `testdata/p5/canonical-vectors.tsv` |
| numeric profile | `numeric_profile` | `testdata/p5/numeric-profile-vectors.json` |

The groups share the node type, so a narrowing can be checked both for leaving a group out and for propagating through the shared module.

- Go: `go test ./...` (the module root is the repository root, so a mutation workspace also holds `testdata/`)
- Rust: `cd rust && cargo test`
- Rust mutation: `cd rust && CIC_FORMS_ROOT=$PWD/.. cargo mutants -o /tmp/mini-mutants`
- Regenerate the extracted sources: `python3 extract.py <cic-primitive-forms clone> [rev]` (the source commit is recorded in `SOURCE`;
  the tests are written for this corpus and are not overwritten)

## CI: one object queue per language

`.github/workflows/object-queue.yml` measures every Go and Rust mutant. The mutants are grouped per source object into tasks; the workers claim
tasks from a queue kept in git refs of this repository until the queue is empty, and `finalize` refuses the run unless every task is done and every
mutant was measured exactly once. The refs are deleted after a successful run.

The queue itself is not copied here: `.github/actions/relay-queue` fetches the scripts of
[CIC_Relay](https://github.com/CentralInfraCore/CIC_Relay) (CC BY-NC-SA 4.0) at a pinned commit. Not included: Proof Planner test narrowing, diff
mode, the executor sandbox.

## What differs from the original

- `go/stubs.go`, `rust/src/access.rs` and `rust/src/lib.rs` are stand-ins for the rest of the library.
- `go/numericprofile.go` drops the parts that need the YAML parser.
- The tests build their input from the canonical JSON of the vectors, so YAML reading is not covered.

## Licence

Apache-2.0, as the source. See [`LICENSE`](LICENSE).

# forms-mini-corpus

A small Rust/Go slice of [cic-primitive-forms](https://github.com/CentralInfraCore/cic-primitive-forms) for fast experiments with proof
planning and mutation-test narrowing. Research material, not a product.

Two groups of peer modules, each checked against vectors both languages share:

| Group | Modules | Vectors |
|---|---|---|
| canonical bytes | `node`, `canonical` | `testdata/p5/canonical-vectors.tsv` |
| numeric profile | `numeric_profile` | `testdata/p5/numeric-profile-vectors.json` |

The groups share the node type, so a narrowing can be checked both for leaving a group out and for propagating through the shared module.

- Go: `cd go && go test ./...`
- Rust: `cd rust && cargo test`
- Rust mutation: `cd rust && CIC_FORMS_ROOT=$PWD/.. cargo mutants -o /tmp/mini-mutants`
- Regenerate the extracted sources: `python3 extract.py <cic-primitive-forms clone> [rev]` (the source commit is recorded in `SOURCE`;
  the tests are written for this corpus and are not overwritten)

## What differs from the original

- `go/stubs.go`, `rust/src/access.rs` and `rust/src/lib.rs` are stand-ins for the rest of the library.
- `go/numericprofile.go` drops the parts that need the YAML parser.
- The tests build their input from the canonical JSON of the vectors, so YAML reading is not covered.

## Licence

Apache-2.0, as the source. See [`LICENSE`](LICENSE).

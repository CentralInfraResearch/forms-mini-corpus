"""The fault cases of this project (faults.py runs them): edits put into a copy of the tree, and the stack each must turn red.

name: (edits, {stack: None for true, or the text the failure shows for false}); an edit is (file, anchor, replacement).
"""


GO_FILE, RS_FILE = "go/numericprofile.go", "rust/src/numeric_profile.rs"
GO_FN = "func NumericProfileToken(t string) bool {"
RS_FN = "pub fn numeric_profile_token(t: &str) -> bool {"
GO_TEST = "func TestNumericProfileTokens(t *testing.T) {"
RS_TEST = "#[test]\nfn numeric_profile_tokens("
GO_ERROR = "func (e *Error) Error() string { return e.Detail }"
UNTESTED = "\n\nfunc Untested(x int) int {\n" + "".join("\tif x == %d {\n\t\treturn %d\n\t}\n" % (n, n) for n in range(40)) + "\treturn 0\n}"


def after(path, anchor, added):
    """An edit: `added` right after the first `anchor` of `path`."""
    return path, anchor, anchor + added


# name: (edits, {stack: None for true, or the text the failure shows for false})
CASES = {
    "go-bug": ([after(GO_FILE, GO_FN, '\n\tif t == "0" {\n\t\treturn false\n\t}')],
               {"unit-go": "--- FAIL", "differential": "input '0'"}),
    "rust-bug": ([after(RS_FILE, RS_FN, '\n    if t == "0" {\n        return false;\n    }')],
                 {"unit-rust": "panicked", "differential": "input '0'"}),
    "divergence": ([after(GO_FILE, GO_FN, '\n\tif t == "7" {\n\t\treturn false\n\t}')],
                   {"unit-go": None, "differential": "input '7'"}),
    "skipped-test": ([after("go/numericprofile_test.go", GO_TEST, "\n\tt.SkipNow()")], {"unit-go": "--- SKIP"}),
    "weak-go-test": ([after("go/numericprofile_test.go", GO_TEST, "\n\treturn")], {"unit-go": None, "mutation-go": "not killed"}),
    "removed-rust-test": ([("rust/tests/numeric_profile.rs", RS_TEST, "fn numeric_profile_tokens(")],
                          {"unit-rust": None, "mutation-rust": "not killed"}),
    "go-fuzz-only": ([after(GO_FILE, GO_FN, "\n\tif len(t) > 1 && t[0] == 'z' {\n\t\treturn true\n\t}")],
                     {"unit-go": None, "fuzz-go": 'accepted "z'}),
    "rust-fuzz-only": ([after(RS_FILE, RS_FN, '\n    if t.len() > 1 && t.starts_with("z") {\n        return true;\n    }')],
                       {"unit-rust": None, "fuzz-rust": "libFuzzer: deadly signal"}),
    "dead-code": ([after("go/stubs.go", GO_ERROR, "\n\nfunc unused() {}")], {"lint": "unused"}),
    "unformatted": ([after(RS_FILE, RS_FN, "\n    let _x  =  1;")], {"lint": "Diff in"}),
    "untested-code": ([after("go/stubs.go", GO_ERROR, UNTESTED)], {"coverage": "coverage below"}),
    "silent-tests": ([("go/canonical_test.go", "// node builds", "func TestMain(m *testing.M) { os.Exit(0) }\n\n// node builds")],
                     {"seeded": "the defect survived"}),
    "banned-crate": ([after("ci/deny.toml", "[bans]\n", 'deny = [{ crate = "serde_json" }]\n')], {"supply": "banned"}),
    "second-engine": ([("go/canonical_test.go", "// node builds", "func TestMain(m *testing.M) { os.Exit(0) }\n\n// node builds")],
                      {"mutesting": "mutants survived"}),
    "tampering": ([], {}),
    "blind-extractor": ([], {}),
}


NIGHTLY_CASES = ("second-engine",)   # their stack is filled on the nightly only; without a base it is a full one

// Not extracted from cic-primitive-forms: the counterpart of go/profile_edge_test.go.
#[test]
fn numeric_profile_empty_tokens() {
    for token in ["", "-"] {
        assert!(
            !forms_mini::numeric_profile_token(token),
            "accepted {token:?}"
        );
    }
}

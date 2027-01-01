use forms_mini::*;

fn vectors(name: &str) -> String {
    let root = std::env::var_os("CIC_FORMS_ROOT").map_or_else(
        || std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join(".."),
        std::path::PathBuf::from,
    );
    std::fs::read_to_string(root.join("testdata/p5").join(name)).unwrap()
}

#[test]
fn numeric_profile_tokens() {
    let c: serde_json::Value =
        serde_json::from_str(&vectors("numeric-profile-vectors.json")).unwrap();
    let tokens = c["tokens"].as_array().unwrap();
    assert!(tokens.len() >= 30, "thin corpus");
    for t in tokens {
        let token = t["token"].as_str().unwrap();
        assert_eq!(
            numeric_profile_token(token),
            t["expect"] == "accept",
            "{token:?}"
        );
    }
}

#[test]
fn check_profile() {
    let wrap = |i| {
        Node::map(vec![(
            "a",
            Node::new(Value::Seq(vec![Node::new(Value::Int(i))])),
        )])
    };
    for i in [0, NUMERIC_PROFILE_LIMIT, -NUMERIC_PROFILE_LIMIT] {
        assert!(check_numeric_profile(&wrap(i)).is_ok(), "{i}");
    }
    for i in [NUMERIC_PROFILE_LIMIT + 1, -NUMERIC_PROFILE_LIMIT - 1] {
        assert!(check_numeric_profile(&wrap(i)).is_err(), "{i}");
    }
    assert!(check_numeric_profile(&Node::new(Value::Unsupported("1.5".into()))).is_err());
}

#[test]
fn later_items_are_checked_and_the_token_is_named() {
    let ok = || Node::new(Value::Int(0));
    let big = || Node::new(Value::Int(NUMERIC_PROFILE_LIMIT + 1));
    for n in [
        Node::new(Value::Seq(vec![ok(), big()])),
        Node::map(vec![("a", ok()), ("b", big())]),
    ] {
        match check_numeric_profile(&n) {
            Err(Error::Profile(m)) => assert_eq!(
                m,
                "the number \"9007199254740992\" is outside cic-poc-numeric/1"
            ),
            other => panic!("{other:?}"),
        }
    }
}

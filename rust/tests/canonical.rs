use forms_mini::*;
use serde_json::Value as J;

fn vectors(name: &str) -> String {
    let root = std::env::var_os("CIC_FORMS_ROOT").map_or_else(
        || std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join(".."),
        std::path::PathBuf::from,
    );
    std::fs::read_to_string(root.join("testdata/p5").join(name)).unwrap()
}

fn node(v: &J) -> Node {
    Node::new(match v {
        J::Null => Value::Null,
        J::Bool(b) => Value::Bool(*b),
        J::Number(n) => Value::Int(n.as_i64().unwrap()),
        J::String(s) => Value::Str(s.clone()),
        J::Array(a) => Value::Seq(a.iter().map(node).collect()),
        J::Object(o) => return Node::map(o.iter().map(|(k, v)| (k.as_str(), node(v))).collect()),
    })
}

#[test]
fn canonical_vectors() {
    let mut ran = 0;
    for line in vectors("canonical-vectors.tsv").lines() {
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let f: Vec<&str> = line.split('\t').collect();
        if f[2] != "in_range" {
            continue;
        }
        let want: String = serde_json::from_str(f[4]).unwrap();
        let got = canonical_bytes(&node(&serde_json::from_str(&want).unwrap())).unwrap();
        assert_eq!(String::from_utf8(got.clone()).unwrap(), want, "{}", f[1]);
        assert_eq!(canonical_digest(&got), f[5], "{}", f[1]);
        ran += 1;
    }
    assert_eq!(ran, 21);
}

#[test]
fn canonical_refusals() {
    let one = || Node::new(Value::Int(1));
    let float = Node::new(Value::Seq(vec![Node::new(Value::Unsupported(
        "1.5".into(),
    ))]));
    assert_eq!(
        canonical_bytes(&float).unwrap_err().reason,
        CANONICAL_UNSUPPORTED_VALUE
    );
    let dup = Node::map(vec![("a", one()), ("b", one()), ("a", one())]);
    let err = canonical_bytes(&dup).unwrap_err();
    assert_eq!(
        err.to_string(),
        format!("no canonical bytes: {CANONICAL_DUPLICATE_KEY}")
    );
}

#[test]
fn canonical_edges() {
    let float = || Node::new(Value::Unsupported("1.5".into()));
    let err = canonical_bytes(&Node::map(vec![("a", float())])).unwrap_err();
    assert_eq!(err.reason, CANONICAL_UNSUPPORTED_VALUE);
    let s = Node::new(Value::Str("\u{1f} ".into()));
    assert_eq!(canonical_bytes(&s).unwrap(), b"\"\\u001f \"");
}

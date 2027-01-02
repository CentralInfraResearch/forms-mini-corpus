//! Answers one line per input line; ci/diffdump/main.go is its peer.
use std::io::BufRead;

use forms_mini::*;
use serde_json::Value as J;

/// Builds the corpus node an input line describes.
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

/// Prints what the Rust side answers for every input line, for the differential test.
fn main() {
    let op = std::env::args().nth(1).unwrap();
    for line in std::io::stdin().lock().split(b'\n') {
        let line = String::from_utf8(line.unwrap()).unwrap();
        if op == "numeric" {
            println!("{}", numeric_profile_token(&line));
            continue;
        }
        match canonical_bytes(&node(&serde_json::from_str(&line).unwrap())) {
            Ok(b) => println!(
                "{} {}",
                String::from_utf8(b.clone()).unwrap(),
                canonical_digest(&b)
            ),
            Err(e) => println!("error: {e}"),
        }
    }
}

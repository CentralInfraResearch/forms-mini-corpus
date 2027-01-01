use forms_mini::*;

#[test]
fn same() {
    let n = Node::new;
    let i = |v| Node::new(Value::Int(v));
    let s = |v: &str| Node::new(Value::Str(v.into()));
    let seq = |v: Vec<Node>| Node::new(Value::Seq(v));
    let cases = [
        (n(Value::Null), n(Value::Null), true),
        (n(Value::Null), i(0), false),
        (n(Value::Bool(true)), n(Value::Bool(true)), true),
        (n(Value::Bool(true)), n(Value::Bool(false)), false),
        (i(1), i(1), true),
        (i(1), i(2), false),
        (s("a"), s("a"), true),
        (s("a"), s("b"), false),
        (
            n(Value::Unsupported("1.5".into())),
            n(Value::Unsupported("1.5".into())),
            true,
        ),
        (
            n(Value::Unsupported("1.5".into())),
            n(Value::Unsupported("2.5".into())),
            false,
        ),
        (seq(vec![i(1)]), seq(vec![i(1)]), true),
        (seq(vec![i(1)]), seq(vec![i(2)]), false),
        (seq(vec![i(1)]), seq(vec![i(1), i(2)]), false),
        (
            Node::map(vec![("a", i(1)), ("b", i(2))]),
            Node::map(vec![("b", i(2)), ("a", i(1))]),
            true,
        ),
        (
            Node::map(vec![("a", i(1))]),
            Node::map(vec![("a", i(1)), ("b", i(2))]),
            false,
        ),
        (
            Node::map(vec![("a", i(1))]),
            Node::map(vec![("b", i(1))]),
            false,
        ),
        (
            Node::map(vec![("a", i(1)), ("a", i(1))]),
            Node::map(vec![("a", i(1)), ("a", i(2))]),
            false,
        ),
        (
            Node::map(vec![("a", i(1)), ("a", i(2))]),
            Node::map(vec![("a", i(2)), ("a", i(1))]),
            true,
        ),
    ];
    for (k, (x, y, want)) in cases.iter().enumerate() {
        assert_eq!(x.same(y), *want, "case {k}");
    }
}

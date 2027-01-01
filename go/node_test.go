package forms

import "testing"

func TestSame(t *testing.T) {
	i := func(v int64) *Node { return &Node{Kind: KindInt, Int: v} }
	m := func(e ...Entry) *Node { return &Node{Kind: KindMap, Entries: e} }
	seq := func(n ...*Node) *Node { return &Node{Kind: KindSeq, Items: n} }
	str := func(s string) *Node { return &Node{Kind: KindStr, Str: s} }
	a, b := Entry{Key: "a", Value: i(1)}, Entry{Key: "b", Value: i(2)}
	for n, c := range []struct {
		x, y *Node
		want bool
	}{
		{&Node{}, &Node{}, true},
		{&Node{}, i(0), false},
		{&Node{Kind: KindBool, Bool: true}, &Node{Kind: KindBool, Bool: true}, true},
		{&Node{Kind: KindBool, Bool: true}, &Node{Kind: KindBool}, false},
		{i(1), i(1), true},
		{i(1), i(2), false},
		{str("a"), str("a"), true},
		{str("a"), str("b"), false},
		{seq(i(1)), seq(i(1)), true},
		{seq(i(1)), seq(i(2)), false},
		{seq(i(1)), seq(i(1), i(2)), false},
		{m(a, b), m(b, a), true},
		{m(a), m(a, b), false},
		{m(a), m(b), false},
		{m(a, a), m(a, Entry{Key: "a", Value: i(2)}), false},
		{m(a, Entry{Key: "a", Value: i(2)}), m(Entry{Key: "a", Value: i(2)}, a), true},
	} {
		if got := c.x.Same(c.y); got != c.want {
			t.Errorf("case %d: %v", n, got)
		}
	}
}

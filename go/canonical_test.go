package forms

import (
	"encoding/json"
	"os"
	"strings"
	"testing"
)

// node builds a Node from a decoded JSON value.
func node(v any) *Node {
	switch x := v.(type) {
	case nil:
		return &Node{Kind: KindNull}
	case bool:
		return &Node{Kind: KindBool, Bool: x}
	case json.Number:
		i, err := x.Int64()
		if err != nil {
			panic(err)
		}
		return &Node{Kind: KindInt, Int: i}
	case string:
		return &Node{Kind: KindStr, Str: x}
	case []any:
		n := &Node{Kind: KindSeq}
		for _, it := range x {
			n.Items = append(n.Items, node(it))
		}
		return n
	case map[string]any:
		n := &Node{Kind: KindMap}
		for k, it := range x {
			n.Entries = append(n.Entries, Entry{Key: k, Value: node(it)})
		}
		return n
	}
	panic("unknown JSON value")
}

func TestCanonicalVectors(t *testing.T) {
	text, err := os.ReadFile("../testdata/p5/canonical-vectors.tsv")
	if err != nil {
		t.Fatal(err)
	}
	ran := 0
	for _, line := range strings.Split(string(text), "\n") {
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		f := strings.Split(line, "\t")
		if f[2] != "in_range" {
			continue
		}
		var want string
		if err := json.Unmarshal([]byte(f[4]), &want); err != nil {
			t.Fatal(err)
		}
		d := json.NewDecoder(strings.NewReader(want))
		d.UseNumber()
		var v any
		if err := d.Decode(&v); err != nil {
			t.Fatal(err)
		}
		got, err := CanonicalBytes(node(v))
		if err != nil || string(got) != want || CanonicalDigest(got) != f[5] {
			t.Errorf("%s: %q %v", f[1], got, err)
		}
		ran++
	}
	if ran != 21 {
		t.Fatalf("ran %d vectors, want 21", ran)
	}
}

func TestCanonicalRefusals(t *testing.T) {
	one := &Node{Kind: KindInt, Int: 1}
	for reason, n := range map[string]*Node{
		CanonicalUnsupportedValue: {Kind: KindSeq, Items: []*Node{{Kind: KindUnsupported, Str: "1.5"}}},
		CanonicalDuplicateKey:     {Kind: KindMap, Entries: []Entry{{Key: "a", Value: one}, {Key: "b", Value: one}, {Key: "a", Value: one}}},
		CanonicalNotUTF8:          {Kind: KindStr, Str: "\xff"},
		CanonicalNilNode:          nil,
	} {
		_, err := CanonicalBytes(n)
		if e, ok := err.(*CanonicalError); !ok || e.Reason != reason {
			t.Errorf("%s: got %v", reason, err)
		}
	}
}

func TestCanonicalEdges(t *testing.T) {
	bad := &Node{Kind: KindStr, Str: "\xff"}
	for name, n := range map[string]*Node{
		"map key":   {Kind: KindMap, Entries: []Entry{{Key: "\xff", Value: &Node{}}}},
		"map value": {Kind: KindMap, Entries: []Entry{{Key: "a", Value: bad}}},
	} {
		got, err := CanonicalBytes(n)
		if e, ok := err.(*CanonicalError); !ok || e.Reason != CanonicalNotUTF8 || got != nil {
			t.Errorf("%s: %q %v", name, got, err)
		}
		if err != nil && err.Error() != "no canonical bytes: not_utf8" {
			t.Errorf("%s: message %q", name, err)
		}
	}
	// the space is the first character that is not escaped
	got, err := CanonicalBytes(&Node{Kind: KindStr, Str: "\x1f "})
	if err != nil || string(got) != `"\u001f "` {
		t.Errorf("boundary: %q %v", got, err)
	}
}

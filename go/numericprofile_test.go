package forms

import (
	"encoding/json"
	"os"
	"testing"
)

func TestNumericProfileTokens(t *testing.T) {
	text, err := os.ReadFile("../testdata/p5/numeric-profile-vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var c struct {
		Tokens []struct{ ID, Token, Expect string }
	}
	if err := json.Unmarshal(text, &c); err != nil {
		t.Fatal(err)
	}
	if len(c.Tokens) < 30 {
		t.Fatal("thin corpus")
	}
	for _, v := range c.Tokens {
		if NumericProfileToken(v.Token) != (v.Expect == "accept") {
			t.Errorf("%s: %q", v.ID, v.Token)
		}
	}
}

func TestCheckNumericProfile(t *testing.T) {
	in := func(i int64) *Node {
		return &Node{Kind: KindMap, Entries: []Entry{{Key: "a", Value: &Node{Kind: KindSeq, Items: []*Node{{Kind: KindInt, Int: i}}}}}}
	}
	for _, i := range []int64{0, NumericProfileLimit, -NumericProfileLimit} {
		if err := CheckNumericProfile(in(i)); err != nil {
			t.Errorf("%d: %v", i, err)
		}
	}
	for _, n := range []*Node{in(NumericProfileLimit + 1), in(-NumericProfileLimit - 1), {Kind: KindUnsupported, Str: "1.5"}} {
		if CheckNumericProfile(n) == nil {
			t.Errorf("accepted %+v", n)
		}
	}
	if CheckNumericProfile(nil) != nil {
		t.Error("nil refused")
	}
}

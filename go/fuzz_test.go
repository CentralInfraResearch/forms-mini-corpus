package forms

import (
	"encoding/json"
	"strconv"
	"testing"
)

// FuzzCanonical: canonical bytes of a string are valid JSON that reads back as the string.
func FuzzCanonical(f *testing.F) {
	f.Add("a<b>\u2028\x00\"\\")
	f.Fuzz(func(t *testing.T, s string) {
		b, err := CanonicalBytes(&Node{Kind: KindStr, Str: s})
		if err != nil {
			return
		}
		var back string
		if err := json.Unmarshal(b, &back); err != nil || back != s {
			t.Fatalf("%q -> %q (%v)", s, b, err)
		}
	})
}

// FuzzNumericToken: an accepted token is the one spelling of an integer within the limit.
func FuzzNumericToken(f *testing.F) {
	f.Add("-9007199254740991")
	f.Fuzz(func(t *testing.T, s string) {
		if !NumericProfileToken(s) {
			return
		}
		i, err := strconv.ParseInt(s, 10, 64)
		if err != nil || strconv.FormatInt(i, 10) != s || i > NumericProfileLimit || i < -NumericProfileLimit {
			t.Fatalf("accepted %q", s)
		}
	})
}

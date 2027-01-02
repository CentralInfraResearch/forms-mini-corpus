// Command diffdump answers one line per input line; rust/examples/diffdump.rs is its peer.
package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"
	"strings"

	forms "formsmini/go"
)

// node builds the corpus node an input line describes.
func node(v any) *forms.Node {
	switch x := v.(type) {
	case nil:
		return &forms.Node{Kind: forms.KindNull}
	case bool:
		return &forms.Node{Kind: forms.KindBool, Bool: x}
	case json.Number:
		i, err := x.Int64()
		if err != nil {
			panic(err)
		}
		return &forms.Node{Kind: forms.KindInt, Int: i}
	case string:
		return &forms.Node{Kind: forms.KindStr, Str: x}
	case []any:
		n := &forms.Node{Kind: forms.KindSeq}
		for _, it := range x {
			n.Items = append(n.Items, node(it))
		}
		return n
	case map[string]any:
		n := &forms.Node{Kind: forms.KindMap}
		for k, it := range x {
			n.Entries = append(n.Entries, forms.Entry{Key: k, Value: node(it)})
		}
		return n
	}
	panic("unknown JSON value")
}

// main prints what the Go side answers for every input line, for the differential test.
func main() {
	in := bufio.NewScanner(os.Stdin)
	in.Buffer(make([]byte, 1<<20), 1<<24)
	for in.Scan() {
		if os.Args[1] == "numeric" {
			fmt.Println(forms.NumericProfileToken(in.Text()))
			continue
		}
		d := json.NewDecoder(strings.NewReader(in.Text()))
		d.UseNumber()
		var v any
		if err := d.Decode(&v); err != nil {
			panic(err)
		}
		b, err := forms.CanonicalBytes(node(v))
		if err != nil {
			fmt.Println("error:", err)
			continue
		}
		fmt.Println(string(b), forms.CanonicalDigest(b))
	}
}

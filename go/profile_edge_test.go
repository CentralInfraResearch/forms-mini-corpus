package forms

import "testing"

// Not extracted from cic-primitive-forms: the second mutation engine of the nightly showed that no test gave these two inputs.
func TestNumericProfileEmptyTokens(t *testing.T) {
	for _, token := range []string{"", "-"} {
		if NumericProfileToken(token) {
			t.Errorf("accepted %q", token)
		}
	}
}

package forms

import (
	"crypto/sha256"
	"encoding/hex"
)

// SHA256Hex is the lowercase hex SHA-256 of b.
func SHA256Hex(b []byte) string {
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:])
}

// ErrProfile is the only error kind of this corpus.
const ErrProfile = "profile"

// Error is a refusal.
type Error struct{ Kind, Detail string }

// Error is the detail.
func (e *Error) Error() string { return e.Detail }

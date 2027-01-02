#!/usr/bin/env python3
"""Cut the Rust/Go peer modules (node, canonical, numeric profile) out of cic-primitive-forms.

usage: extract.py <cic-primitive-forms clone> [<rev>]; reads committed blobs only, never the work tree.
"""
import pathlib, re, subprocess, sys

src, rev = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "HEAD")
out = pathlib.Path(__file__).resolve().parent


def git(*a):
    """Run git and return its output."""
    return subprocess.run(["git", "-C", src, *a], check=True, capture_output=True, text=True).stdout


def show(path):
    """The content of one file at the pinned source commit."""
    return git("show", f"{rev}:{path}")


def put(path, text):
    """Write one extracted file of the corpus."""
    p = out / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def cut(text, start, end):
    """Remove text from marker start up to marker end; both must exist."""
    a, b = text.index(start), text.index(end)
    return text[:a] + text[b:]


# verbatim copies
for f in ("go/node.go", "go/canonical.go", "rust/src/node.rs", "rust/src/canonical.rs",
          "rust/src/numeric_profile.rs", "testdata/p5/canonical-vectors.tsv",
          "testdata/p5/numeric-profile-vectors.json"):
    put(f, show(f))

# Go numeric profile: drop the two parts that need the YAML parser
go = show("go/numericprofile.go")
go = cut(go, "// looksNumeric reports", "// profileError is")
go = cut(go, "// ParsePoC reads", "// CheckNumericProfile checks")
put("go/numericprofile.go", go)

# stubs standing in for the rest of the library
put("go.mod", "module formsmini\n\ngo 1.25\n")
put("go/stubs.go", '''package forms

import (
\t"crypto/sha256"
\t"encoding/hex"
)

// SHA256Hex is the lowercase hex SHA-256 of b.
func SHA256Hex(b []byte) string {
\tsum := sha256.Sum256(b)
\treturn hex.EncodeToString(sum[:])
}

// ErrProfile is the only error kind of this corpus.
const ErrProfile = "profile"

// Error is a refusal.
type Error struct{ Kind, Detail string }

// Error is the detail.
func (e *Error) Error() string { return e.Detail }
''')
put("rust/src/access.rs", '''use sha2::{Digest, Sha256};

/// Lowercase hex SHA-256 of `bytes`.
pub fn sha256_hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}
''')
put("rust/src/lib.rs", '''pub mod access;
pub mod canonical;
pub mod node;
pub mod numeric_profile;

/// The only refusal of this corpus.
#[derive(Debug)]
pub enum Error {
    Profile(String),
}

pub use canonical::*;
pub use node::*;
pub use numeric_profile::*;
''')
put("rust/Cargo.toml", '''[package]
name = "forms-mini"
version = "0.0.0"
edition = "2021"

[dependencies]
sha2 = "0.10"

[dev-dependencies]
serde_json = "1"
''')
put("SOURCE", f"cic-primitive-forms {git('rev-parse', rev).strip()}\n")

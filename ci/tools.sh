#!/usr/bin/env bash
# The tools one stack needs, at pinned versions. Usage: tools.sh <stack>. The cargo tools come from the workflow (install-action).
set -euo pipefail
stack=$1
bin="$RUNNER_TEMP/bin"
mkdir -p "$bin"
echo "$bin" >> "$GITHUB_PATH"
is() { [ "$stack" = "$1" ] || [ "$stack" = faults ]; }
goinstall() { GOBIN="$bin" go install "$1"; }
goinstall_127() { GOTOOLCHAIN=go1.27.2 goinstall "$1"; }

if is checks && [ -f ci/tools-checks.sh ]; then
  source ci/tools-checks.sh   # the project's own tools of its declared checks
fi
if is lint; then
  rustup component add rustfmt clippy --toolchain "$RUST_TOOLCHAIN"
  goinstall honnef.co/go/tools/cmd/staticcheck@v0.6.1
  goinstall golang.org/x/tools/cmd/deadcode@v0.44.0
fi
if is mutesting; then   # the second engine needs the newer Go
  goinstall_127 github.com/avito-tech/go-mutesting/cmd/go-mutesting@v0.0.0-20261002081621-9ce5f731e321
fi
if is supply; then
  goinstall golang.org/x/vuln/cmd/govulncheck@v1.11.0
fi
if is coverage; then
  rustup component add llvm-tools-preview --toolchain "$RUST_TOOLCHAIN"
  rustup toolchain install nightly-2026-10-17 --profile minimal --component llvm-tools-preview
  pip install -q -r "$FORMS/tools/requirements.txt"
  (cd "$FORMS/tools/branchcov/go" && GOTOOLCHAIN=go1.27.2 go build -o "$bin/gobranch" ./cmd/gobranch)
  (cd "$FORMS/tools/branchcov/rust" && RUSTUP_TOOLCHAIN=nightly-2026-10-17 CARGO_TARGET_DIR="$RUNNER_TEMP/rustbranch" cargo build -q --release --locked)
  cp "$RUNNER_TEMP/rustbranch/release/rustbranch" "$bin/"
  echo "GOBRANCH=$bin/gobranch" >> "$GITHUB_ENV"
  echo "RUSTBRANCH=$bin/rustbranch" >> "$GITHUB_ENV"
fi
if is mutation-go; then
  (cd "$RELAY/tools/objmutexec" && GOFLAGS=-mod=readonly go build -o "$bin/objmutexec" .)
  echo "OBJMUTEXEC=$bin/objmutexec" >> "$GITHUB_ENV"
fi
if [ "$stack" = fuzz-rust ] || [ "$stack" = faults ]; then
  rustup toolchain install "$FUZZ_NIGHTLY" --profile minimal
fi
if [ "$stack" = faults ]; then   # the faults run the whole pipeline
  rustup component add rust-analyzer --toolchain "$RUST_TOOLCHAIN"
  for x in typeddeps scipdeps; do (cd "$FORMS/tools/proof-plan/extractor/$x" && go build -trimpath -buildvcs=false -o "$bin/$x" .); done
  goinstall "$GO_MUTANTS"
  (cd "$RELAY" && GOFLAGS=-mod=readonly go build -o "$bin/cidag" ./tools/cidag)
  echo "TYPEDDEPS=$bin/typeddeps" >> "$GITHUB_ENV"
  echo "SCIPDEPS=$bin/scipdeps" >> "$GITHUB_ENV"
  echo "CIDAG=$bin/cidag" >> "$GITHUB_ENV"
  echo "RUST_ANALYZER=$(rustup which --toolchain "$RUST_TOOLCHAIN" rust-analyzer)" >> "$GITHUB_ENV"
fi

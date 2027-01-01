#!/usr/bin/env bash
# Build the catalogue and the task set of one language. Env: RELAY (queue scripts), T (output directory), MAX_WORKERS.
# Go needs go-mutants on PATH and OBJINVENTORY; Rust needs cargo-mutants and cargo-llvm-cov.
set -euo pipefail
lang=$1
cd "$(git rev-parse --show-toplevel)"
mkdir -p "$T"
common=(--jobs 1 --min-task-seconds 2 --max-workers "${MAX_WORKERS:-4}" --isolation process --out "$T/taskset.json")
case $lang in
go)
  go-mutants list --json --profile all --include 'go/*.go' > "$T/catalogue.json"
  ls go/*.go | grep -v '_test\.go$' | sort > "$T/files.txt"
  mapfile -t files < "$T/files.txt"
  "$OBJINVENTORY" "${files[@]}" > "$T/inventory.json"
  printf '{"go-mutants": "%s"}\n' "${GO_MUTANTS:-local}" > "$T/tools.json"
  python3 "$RELAY/scripts/object_queue.py" tasks --catalogue "$T/catalogue.json" --inventory "$T/inventory.json" \
    --module formsmini --root . --costs "$RELAY/scripts/objqueue_costs.json" --tools "$T/tools.json" "${common[@]}"
  ;;
rust)
  cd rust
  cargo mutants --workspace --list --json > "$T/list.json"
  cargo llvm-cov --all --locked --json --output-path "$T/llvm-cov.json"
  printf '{"cargo-mutants": "%s", "rustc": "%s"}\n' "$(cargo mutants --version | awk '{print $2}')" "$(rustc --version | awk '{print $2}')" > "$T/tools.json"
  python3 "$RELAY/scripts/object_queue_rust.py" tasks --rust-list "$T/list.json" --llvm-cov "$T/llvm-cov.json" --root . --prefix "$PWD/" \
    --costs "$RELAY/scripts/objqueue_costs_rust.json" --tools "$T/tools.json" --catalogue-out "$T/catalogue.json" "${common[@]}"
  ;;
*) echo "usage: plan.sh go|rust" >&2; exit 2 ;;
esac

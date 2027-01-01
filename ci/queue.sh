#!/usr/bin/env bash
# One queue step of one language: queue.sh go|rust publish|wanted|worker|finalize|cleanup [args].
# Env: RELAY, NAMESPACE, T (the plan directory); OBJMUTEXEC for a Go worker.
set -euo pipefail
lang=$1 step=$2
shift 2
cd "$(git rev-parse --show-toplevel)"
[ "$lang" = rust ] && cd rust
q=("$RELAY/scripts/object_queue.py" "$step" --namespace "$NAMESPACE")
policy=(--policy "$RELAY/scripts/objqueue_policy.json")
case $step in
publish) python3 "${q[@]}" --taskset "$T/taskset.json" --if-absent "$@" ;;
wanted) python3 "${q[@]}" "${policy[@]}" "$@" ;;
worker)
  if [ "$lang" = go ]; then
    ex=("$OBJMUTEXEC" serve --root . --jobs 1 --tests covering --include 'go/*.go')
  else
    ex=(python3 "$RELAY/scripts/objmutexec_rust.py" serve --root .)
  fi
  python3 "${q[@]}" "${policy[@]}" --isolation process "$@" --executor "${ex[@]}" ;;
finalize) python3 "${q[@]}" "${policy[@]}" --catalogue "$T/catalogue.json" --out "$T/final.json" --log-out "$T/log.json" "$@" ;;
cleanup) python3 "${q[@]}" "$@" ;;
*) echo "unknown step $step" >&2; exit 2 ;;
esac

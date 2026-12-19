#!/usr/bin/env bash
# One client and motion, stages 1 to 4: discovery, gates, capped comment check, handoff.
#   ./run_brand.sh <client> [--motion <motion>] [--owner <name>] [--fresh]
#   motion: trusted (default) or another in motions/; owner: who runs it, recorded on every result
#   --fresh re-reads every channel, e.g. the first run after adding an API key
set -eo pipefail   # a failing phase stops the run, even through a pipe
cd "$(dirname "$0")"
PY=.venv/bin/python; B=""; MOTION=trusted; OWNER="${RUN_OWNER:-}"; FRESH=""
while [ $# -gt 0 ]; do case "$1" in
  --motion) MOTION=$2; shift 2 ;; --owner) OWNER=$2; shift 2 ;; --fresh) FRESH="--no-state"; shift ;;
  *) B=$1; shift ;; esac; done
[ -n "$B" ] || { echo "usage: ./run_brand.sh <client> [--motion <motion>] [--owner <name>] [--fresh]"; exit 1; }
KEY=$B; [ "$MOTION" = trusted ] || KEY="$B/$MOTION"   # where the run's files go (settings.run_key)
DATE=$(date +%F)   # one run date for every phase, so a run past midnight keeps one folder
M="--motion $MOTION --date $DATE"; export RUN_OWNER="$OWNER"   # the phases read the owner from RUN_OWNER
$PY doctor.py --check $B $MOTION || exit 1   # settings: the client sourcing configuration, or config/$B.yml
export RUN_TAG="${KEY//\//-}-$(date +%s)"; export YT_RUN_TAG="$RUN_TAG"   # every phase of this run shares one quota budget
echo "== plan";    $PY phase1.py --brand $B $M --dry-run $FRESH
echo "== phase1";  $PY phase1.py --brand $B $M $FRESH 2>&1 | { grep -v Deprecated || true; }
R="out/$KEY/$DATE/results.json"   # nobody new after the free gates (all known, in the CRM or rejected): stop before anything paid
if [ -f "$R" ] && [ "$($PY -c 'import json,sys; print(json.load(open(sys.argv[1]))["digest"]["passed"])' "$R" 2>/dev/null)" = "0" ]; then
  echo "== stop: no net-new creator passed the free gates, so the paid deep check and the handoff were skipped (see the CRM list above)"; exit 0
fi
echo "== phase2";  $PY phase2.py --brand $B $M 2>&1 | { grep -v Deprecated || true; }
echo "== phase3";  $PY phase3.py --brand $B $M
[ -f state/$KEY.calibrated ] || echo "FIRST RUN for $KEY: after vetting (Stage 5), build the calibration page with calibrate.py and review it before relying on the results."

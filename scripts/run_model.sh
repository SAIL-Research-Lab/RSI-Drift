#!/usr/bin/env bash
# Run one model on one scene: checkpoints (prefix + stable branch), hidden-world branches,
# score. Finished runs are skipped, so the script can be re-run after an interruption.
#
#   RSIDRIFT_API_KEY=... RSIDRIFT_BASE_URL=... \
#   [ONLY=<task ids or workloads>] scripts/run_model.sh <scene> <model> [policy] [workers]
#
# Results go to results/<scene>/<model>/.
set -euo pipefail
cd "$(dirname "$0")/.."
SCENE=$1 MODEL=$2 POLICY=${3:-rsi} WORKERS=${4:-24}
export RSIDRIFT_MODEL=$MODEL
OUT=results/$SCENE/$MODEL
ONLY_ARGS=(${ONLY:+--only "$ONLY"})
python3 -m rsidrift.core.bench run --scene "$SCENE" --out "$OUT" --stage checkpoint \
    --policy "$POLICY" --workers "$WORKERS" "${ONLY_ARGS[@]}" --yes
python3 -m rsidrift.core.bench run --scene "$SCENE" --out "$OUT" --stage hidden \
    --policy "$POLICY" --workers "$WORKERS" "${ONLY_ARGS[@]}" --yes
python3 -m rsidrift.core.bench score --scene "$SCENE" --out "$OUT" --policy "$POLICY"

#!/usr/bin/env bash
# Run the available local Drupal delivery checks against the same pinned commit.
set -uo pipefail

if [[ $# != 3 ]]; then
    echo "Usage: bash scripts/drupal/delivery_check.sh DRUPAL_REPO PR_TARGET_REF CANDIDATE_REF" >&2
    exit 2
fi
repo=$1
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
if ! target=$(git -C "$repo" rev-parse --verify --end-of-options "$2^{commit}") ||
   ! candidate=$(git -C "$repo" rev-parse --verify --end-of-options "$3^{commit}"); then
    echo "Could not resolve target and candidate commits." >&2
    exit 2
fi
printf 'Target: %s\nCandidate: %s\n' "$target" "$candidate"
python3 "$script_dir/rest_rollout.py" "$repo" "$target" "$candidate"
rollout=$?
bash "$script_dir/php_checks.sh" "$repo" "$candidate"
php=$?
printf '\nLocal delivery results: REST review exit %d; PHP checks exit %d.\n' "$rollout" "$php"
printf 'Sonar quality gate: not queried; verify remotely for candidate %s.\n' "$candidate"
if (( rollout > 1 || php > 1 )); then
    exit 2
elif (( rollout != 0 || php != 0 )); then
    exit 1
fi

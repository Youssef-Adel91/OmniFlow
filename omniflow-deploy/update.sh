#!/usr/bin/env bash
# update.sh - routine update of a running server: backup, pull, rebuild, migrate.
# Usage:  ./update.sh            code update (deploy.sh already runs alembic upgrade head)
#         ./update.sh --seed     also run the plan and persona seeds (first deploy, or when they changed)
#         ./update.sh --help
# Seeds run ONLY with --seed. Stops at the first failing step.
# NOT TESTED on a real server yet. Run the first time with someone watching.
set -euo pipefail

main() {
  local seed=0
  for arg in "$@"; do
    case "$arg" in
      --seed) seed=1 ;;
      -h|--help) sed -n '2,8p' "${BASH_SOURCE[0]}"; return 0 ;;
      *) echo "unknown option: $arg (use --seed or --help)" >&2; return 2 ;;
    esac
  done

  local deploy_dir compose before after
  deploy_dir="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
  cd "$deploy_dir"
  compose="docker compose --env-file .env.prod -f docker-compose.prod.yml"
  [ -f .env.prod ] || { echo "ERROR: .env.prod not found in $deploy_dir" >&2; return 1; }

  before="$(git -C .. rev-parse --short HEAD)"
  echo "current commit: $before"

  echo "1/4 backup before touching anything"
  ./backup.sh

  echo "2/4 pull the latest main (fast-forward only)"
  git -C .. fetch origin main
  if ! git -C .. merge --ff-only origin/main; then
    echo "ERROR: fast-forward failed (local edits or diverged history on the server). Nothing was rebuilt." >&2
    echo "       Still running commit $before. Fix the working tree, then re-run." >&2
    return 1
  fi
  after="$(git -C .. rev-parse --short HEAD)"
  echo "commit: $before -> $after"

  echo "3/4 rebuild, migrate, restart (deploy.sh)"
  ./deploy.sh

  if [ "$seed" -eq 1 ]; then
    echo "4/4 seeds"
    $compose run --rm --no-deps migrate python -m src.shared.services.billing.plan_seed seed
    $compose run --rm --no-deps migrate python -m src.shared.services.personas seed --update
  else
    echo "4/4 seeds skipped (add --seed when plans or personas changed)"
  fi
  echo "done: now on commit $after. Check: curl -fsS https://YOUR_DOMAIN/health/ready"
}

# bash reads a script as it runs; the merge above can rewrite this very file.
# Everything lives in main() and we exit right after it, so the rewrite is harmless.
main "$@"
exit $?

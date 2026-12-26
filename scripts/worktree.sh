#!/usr/bin/env bash
# One isolated copy per task: own branch, containers, database and port.
#   scripts/worktree.sh add NAME [BASE]   create it and start the site
#   scripts/worktree.sh remove NAME       stop it and delete the copy; the branch stays
set -euo pipefail

main=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")
action=${1:-}
name=${2:-}
[[ $action =~ ^(add|remove)$ && $name =~ ^[a-z][a-z0-9-]*$ ]] || { sed -n '2,4p' "$0"; exit 2; }
path="$(dirname "$main")/$(basename "$main")-worktrees/$name"

if [[ $action == remove ]]; then
  # Checked first, so that containers and data survive when work is still uncommitted.
  [[ -z $(git -C "$path" status --porcelain) ]] || { echo "Uncommitted changes in $path"; exit 1; }
  (cd "$path" && docker compose down --volumes --rmi local)
  git -C "$main" worktree remove "$path"
  echo "Removed. Branch $name is still there."
  exit
fi

port=8100
while ss -ltnH "sport = :$port" | grep -q . || grep -qs "^PORT=$port$" "$(dirname "$path")"/*/.env; do port=$((port + 1)); done

git -C "$main" worktree add -b "$name" "$path" "${3:-main}"
# Keys of outside services stay in the main checkout: agents read this file. Add one by hand where a task needs it.
grep -vE '^(PORT|COMPOSE_PROJECT_NAME|(export +)?(AI_|MISTRAL_|INFOMANIAK_)[A-Z_]*|[A-Z_]*(API_KEY|API_TOKEN))=' "$main/.env" >"$path/.env"
printf 'PORT=%s\nCOMPOSE_PROJECT_NAME=gemeindeweb-%s\n' "$port" "$name" >>"$path/.env"
cd "$path"
docker compose up -d --build --quiet-pull
docker compose exec -T web python manage.py migrate --verbosity 0
docker compose exec -T web python manage.py load_commune demo/musterwil
echo "Folder: $path"
echo "Site:   http://localhost:$port"

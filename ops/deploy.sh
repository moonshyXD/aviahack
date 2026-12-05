#!/usr/bin/env bash
# Receiver for the restricted GitHub Actions SSH key.
set -euo pipefail

[[ ${SSH_ORIGINAL_COMMAND:-} =~ ^deploy\ ([0-9a-f]{40})$ ]] || exit 2
revision=${BASH_REMATCH[1]}
root="$HOME/lumo"
mkdir -p "$root/releases"
exec 9>"$root/deploy.lock"
flock -x 9
incoming=$(mktemp -d "$root/releases/$revision.XXXXXXXX")
trap 'rm -rf -- "$incoming"' EXIT
tar --extract --gzip --no-same-owner --file=- --directory="$incoming"
test -s "$incoming/frontend/dist/index.html"
test -s "$HOME/.config/aviahack/deepseek.env"
encoder_image() {
  local release=$1
  if [[ -s "$release/.encoder-image" ]]; then
    cat "$release/.encoder-image"
  else
    printf 'lumo-api:%s\n' "$(basename "$release" | cut -d. -f1)"
  fi
}
compose() {
  local release=$1
  shift
  local storage=()
  if [[ -f /var/lib/lumo-corpus/compose.storage.yaml ]]; then
    storage=(-f /var/lib/lumo-corpus/compose.storage.yaml)
  fi
  sudo -n env LUMO_LLM_ENV_FILE="$HOME/.config/aviahack/deepseek.env" \
    TROUT_PORT=5188 TROUT_WEB_DIR="$release/frontend/dist" \
    LUMO_IMAGE="lumo-api:$(basename "$release" | cut -d. -f1)" LUMO_ENCODER_IMAGE="$(encoder_image "$release")" \
    docker compose -p lumo -f "$release/compose.yaml" -f "$release/ops/compose.release.yaml" "${storage[@]}" "$@"
}
previous=$(readlink -f "$root/current" || true)
same_encoder() {
  [[ -f "$previous/service/encoder.py" ]] || return 1
  local path
  for path in service/encoder.py service/Dockerfile.hybrid service/requirements.txt requirements.txt; do
    cmp -s "$previous/$path" "$incoming/$path" || return 1
  done
  diff -qr "$previous/sites/corpus_mcp" "$incoming/sites/corpus_mcp" >/dev/null
}
if same_encoder && sudo -n docker image inspect "$(encoder_image "$previous")" >/dev/null 2>&1; then
  encoder_image "$previous" > "$incoming/.encoder-image"
fi
compose "$incoming" build api
if compose "$incoming" up -d --no-build &&
   curl -fsS --retry 80 --retry-all-errors --retry-delay 2 --retry-max-time 180 --max-time 5 \
     http://127.0.0.1:5188/api/analysis-modes | python3 -c 'import json,sys; assert json.load(sys.stdin)["deepseek"]' &&
   curl -fsS --max-time 5 http://127.0.0.1:5188/ -o /dev/null &&
   compose "$incoming" exec -T api python -c 'import os; from service.__main__ import configured_corpus; c=configured_corpus(); pin=os.getenv("SITES_SEARCH_PUBLICATION"); assert not pin or c.search_publication == pin; print(len(c.originals(c.publication())), "verified originals")' &&
   curl -fsS --max-time 150 'http://127.0.0.1:5188/api/corpus/search?q=MMEL' |
     python3 -c 'import json,sys; r=json.load(sys.stdin); assert r["variant"]=="bm25+bge-m3-dense/rrf20" and r["items"]'; then
  ln -sfn "$incoming" "$root/next"
  mv -Tf "$root/next" "$root/current"
  trap - EXIT
  # Keep the active release and its immediate predecessor for rollback.
  for old in "$root"/releases/*; do
    [[ -d "$old" && "$old" != "$incoming" && "$old" != "$previous" ]] || continue
    old_tag=$(basename "$old" | cut -d. -f1)
    [[ "$old_tag" =~ ^[0-9a-f]{40}$ ]] || continue
    if [[ "$old_tag" != "$revision" && "${previous##*/}" != "$old_tag".* &&
          "lumo-api:$old_tag" != "$(encoder_image "$incoming")" && "lumo-api:$old_tag" != "$(encoder_image "$previous")" ]]; then
      sudo -n docker image rm "lumo-api:$old_tag" >/dev/null 2>&1 || true
    fi
    rm -rf -- "$old"
  done
  echo "Deployed $revision"
else
  if [[ -f "$previous/compose.yaml" ]]; then
    compose "$previous" up -d --no-build
  fi
  exit 1
fi

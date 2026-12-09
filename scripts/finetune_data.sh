#!/usr/bin/env bash
# M10 fine-tuning data on the laptop, inside Docker (no local Python needed). Run from the repo root in Git Bash.
#
#   scripts/finetune_data.sh draft    re-draft labels with the hosted teacher (asks for the Groq key; ~15-25 min)
#   scripts/finetune_data.sh check    hand-check test examples (interactive; run once per member, --who is asked)
#   scripts/finetune_data.sh write    write data/finetune/train.jsonl and test.jsonl (test = hand-checked rows only)
#
# The key is read from the terminal and passed to the container as an env var; it is never written to a file.
set -euo pipefail
cd "$(dirname "$0")/.."
STEP="${1:-}"
export MSYS_NO_PATHCONV=1
HOST_DIR="$(pwd -W 2>/dev/null || pwd)"
TTY=(-i); [ -t 0 ] && TTY=(-it)
RUN=(docker run --rm "${TTY[@]}" -v "$HOST_DIR:/w" -v scd-pip-cache:/root/.cache -w /w)
WINPTY=(); if [[ "${OSTYPE:-}" == msys* ]] && command -v winpty >/dev/null && [ -t 0 ]; then WINPTY=(winpty); fi
SETUP='pip install -q -r requirements-dev.txt >/dev/null 2>&1 || pip install -r requirements-dev.txt;
export PYTHONPATH=$(python -c "import tomllib;print(\":\".join(tomllib.load(open(\"pyproject.toml\",\"rb\"))[\"tool\"][\"pytest\"][\"ini_options\"][\"pythonpath\"]))");'
case "$STEP" in
  draft)
    read -rsp "Groq API key (gsk_...): " KEY; echo
    "${WINPTY[@]}" "${RUN[@]}" -e LLM_API_KEY="$KEY" \
      -e LLM_BASE_URL=https://api.groq.com/openai/v1 -e LLM_MODEL=openai/gpt-oss-120b \
      -e 'LLM_EXTRA_BODY={"reasoning_effort": "medium", "include_reasoning": false}' \
      -e LLM_MIN_MAX_TOKENS=3000 -e TEACHER_PAUSE_S=2.5 python:3.12-slim \
      bash -c "$SETUP python -m finetune.build_dataset --ideas 64 && python -m finetune.split" ;;
  check)
    read -rp "Your name (recorded as checked_by): " WHO
    "${WINPTY[@]}" "${RUN[@]}" -e WHO="$WHO" python:3.12-slim bash -c "$SETUP python -m finetune.check --who \"\$WHO\"" ;;
  write)
    "${WINPTY[@]}" "${RUN[@]}" python:3.12-slim bash -c "$SETUP python -m finetune.split --write && wc -l data/finetune/train.jsonl data/finetune/test.jsonl" ;;
  *) sed -n 2,8p "$0"; exit 1 ;;
esac

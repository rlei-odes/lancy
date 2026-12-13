#!/usr/bin/env bash
# Updates the LLM to the newest build of LLM_IMAGE and the newest snapshot of
# LLM_MODEL_REPO, then checks what Lancy relies on: a JSON-schema answer, a
# forced tool call, thinking kept out of the answer text, and (LLM_API_KEY
# set) that requests without the key are refused. If the new LLM does
# not come up or a check fails, the previous image and snapshot are restored
# and the script exits with 1. Nothing new: exits with 0 and changes nothing.
#
#   ./update-llm.sh            # by hand, or from the systemd timer (docs/deployment/llm-host.md)
#
# Needs docker and the .env next to compose.yaml; everything else runs inside
# the vLLM image.
set -euo pipefail
cd "$(dirname "$0")"
set -a
. ./.env
set +a

image=${LLM_IMAGE:-vllm/vllm-openai:qwen4}
repo=${LLM_MODEL_REPO:-RadixArk/Qwen4-35B-A3B-NVFP4}
name=${LLM_SERVED_NAME:-qwen4-35b-a3b}
ref="$HF_CACHE/hub/models--${repo//\//--}/refs/main"
log() { echo "$(date -Is) $*"; }

old_image=$(docker image inspect --format '{{.Id}}' "$image" 2>/dev/null || true)
old_rev=$(cat "$ref" 2>/dev/null || true)

log "pulling $image"
docker compose pull llm
log "downloading the newest snapshot of $repo"
docker run --rm -e HF_HUB_OFFLINE=0 -e HF_HUB_DISABLE_TELEMETRY=1 \
    -v "$HF_CACHE:/root/.cache/huggingface" --entrypoint python3 "$image" \
    -c 'import sys; from huggingface_hub import snapshot_download; snapshot_download(sys.argv[1])' "$repo"

new_image=$(docker image inspect --format '{{.Id}}' "$image")
new_rev=$(cat "$ref")
if [[ "$new_image" == "$old_image" && "$new_rev" == "$old_rev" ]]; then
    log "up to date: image ${new_image:7:12}, snapshot ${new_rev:0:8}"
    exit 0
fi
log "new: image ${old_image:7:12} -> ${new_image:7:12}, snapshot ${old_rev:0:8} -> ${new_rev:0:8}"

# Waits until the LLM's health check passes (the model loads in 1-3 minutes,
# longer on a fresh snapshot), at most 20 minutes.
healthy() {
    for _ in $(seq 1 120); do
        state=$(docker inspect --format '{{.State.Health.Status}}' "$(docker compose ps -q llm)" 2>/dev/null || echo none)
        [[ "$state" == healthy ]] && return 0
        [[ "$(docker inspect --format '{{.State.Status}}' "$(docker compose ps -q llm)" 2>/dev/null)" == exited ]] && return 1
        sleep 10
    done
    return 1
}

# The three requests of docs/deployment/llm-host.md ("Check"), run inside the
# container against its own port, with the API key if one is set; with a key,
# also that a request without it is refused.
checks() {
    docker compose exec -T llm python3 - "$name" <<'EOF'
import json, os, sys, urllib.error, urllib.request

name = sys.argv[1]
key = os.environ.get("VLLM_API_KEY", "")
auth = {"Authorization": f"Bearer {key}"} if key else {}

def ask(body, headers=auth):
    req = urllib.request.Request("http://localhost:8000/v1/chat/completions", json.dumps({"model": name, **body}).encode(),
                                 {"Content-Type": "application/json", **headers})
    return json.load(urllib.request.urlopen(req, timeout=300))["choices"][0]["message"]

# With a key set, a request without it is refused.
if key:
    try:
        ask({"messages": [{"role": "user", "content": "x"}], "max_tokens": 1}, headers={})
        raise AssertionError("a request without the API key was answered")
    except urllib.error.HTTPError as e:
        assert e.code == 401, f"without the API key: HTTP {e.code}"

schema = {"type": "object", "properties": {"name": {"type": "string"}, "hex": {"type": "string"}},
          "required": ["name", "hex"], "additionalProperties": False}
m = ask({"messages": [{"role": "user", "content": "Name a colour and its hex code."}], "max_tokens": 4096,
         "response_format": {"type": "json_schema", "json_schema": {"name": "c", "strict": True, "schema": schema}}})
data = json.loads(m["content"])
assert set(data) == {"name", "hex"}, f"structured output: {m['content']!r}"

tool = {"type": "function", "function": {"name": "search", "description": "Search the documents",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}}
m = ask({"messages": [{"role": "user", "content": "Find the torque spec for M8 bolts."}], "max_tokens": 4096,
         "tools": [tool], "tool_choice": "required"})
calls = m.get("tool_calls") or []
assert calls and all(json.loads(c["function"]["arguments"]).get("query") for c in calls), f"tool call: {m!r}"

m = ask({"messages": [{"role": "user", "content": "Is 391 prime? Answer yes or no."}], "max_tokens": 4096})
assert m["content"] and "<think>" not in m["content"], f"reasoning in the answer: {m['content']!r}"
print("checks passed")
EOF
}

# Recreated even when only the snapshot changed: the container's configuration
# is the same then, and compose would keep the old process.
docker compose up -d --force-recreate llm
if healthy && checks; then
    log "updated: image ${new_image:7:12}, snapshot ${new_rev:0:8}"
    docker image prune -f >/dev/null
    exit 0
fi

log "the new LLM failed; restoring image ${old_image:7:12}, snapshot ${old_rev:0:8}"
docker compose logs --tail 50 llm || true
if [[ -n "$old_image" ]]; then docker tag "$old_image" "$image"; fi
if [[ -n "$old_rev" ]]; then echo -n "$old_rev" > "$ref"; fi
docker compose up -d --force-recreate llm
healthy && log "restored" || log "restore did not come up: check docker compose logs llm"
exit 1

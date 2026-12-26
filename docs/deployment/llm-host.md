# LLM host: DGX Spark

The Spark serves Lancy's LLM on vLLM
([`deploy/llm/compose.yaml`](../../deploy/llm/compose.yaml)). With the
profile `retrieval` it also serves the reranker and the table reader, for an
app host with a 20 GB GPU ([layout-20gb-gpu.md](layout-20gb-gpu.md)):

| Service | Model | Port | Profile | Used by |
|---|---|---|---|---|
| `llm` | Qwen4-35B-A3B, NVFP4 (`RadixArk/Qwen4-35B-A3B-NVFP4`), served as `qwen4-35b-a3b` | 8000 | always | answers, the agent loop, batch analysis |
| `reranker` | Qwen3-Reranker-4B, bf16 | 8002 | `retrieval` | every search |
| `table-reader` | PaddleOCR-VL | 8003 | `retrieval` | ingest of PDFs (tables) |

The LLM follows a moving image tag and is kept on its newest build by
`update-llm.sh`, which checks every update and goes back if a check fails
([Updates](#updates)). The reranker and the table reader stay on the build
their scores were measured with: a new build of a retrieval model is a
retrieval change, measured on the golden sets before it is adopted.

## Prerequisites

- DGX OS with Docker and the NVIDIA Container Toolkit (both preinstalled).
  Check: `docker run --rm --gpus all ubuntu nvidia-smi` lists the GB10.
- Disk: about 44 GB for Qwen4's weights (with `retrieval`, 10 GB more for the
  reranker and the table reader) plus about 25 GB per vLLM image. `update-llm.sh` keeps the previous
  image and snapshot until an update has passed its checks, so leave room for
  a second copy of the LLM.
- Nothing else on the Spark: the memory shares below assume the Spark runs
  only this Compose project. The development stack (`deploy/dev/`, with its
  reranker and table reader on the same ports 8002 and 8003) and this one do
  not run side by side.

## Install

All commands run on the Spark as a user in the `docker` group.

### 1. Files

The host needs the release's files for the LLM host, and the reranker's
chat template from the app host's folder beside them (`../app/`), from the
same release tag as the app host:

```bash
sudo mkdir -p /srv/lancy/llm /srv/lancy/app && sudo chown -R "$USER" /srv/lancy
cd /srv/lancy/llm
V=v0.12.0   # the release (x-release-please-version)
B=https://raw.githubusercontent.com/rlei-odes/lancy/$V/deploy
for f in compose.yaml .env.example update-llm.sh; do curl -fsSLO "$B/llm/$f"; done
curl -fsSL -o ../app/qwen3_reranker.jinja "$B/app/qwen3_reranker.jinja"
chmod +x update-llm.sh
cp .env.example .env && chmod 600 .env    # .env starts with a dot: ls -la lists it
```

A clone of the repository works the same way (`git checkout $V`, then
`deploy/llm/`).

Edit `.env` ([`deploy/llm/.env.example`](../../deploy/llm/.env.example)):

| Variable | Default | Meaning |
|---|---|---|
| `COMPOSE_PROFILES` | empty | empty: the LLM only; `retrieval`: also the reranker and the table reader |
| `HF_CACHE` | `/home/lancy/.cache/huggingface` | Hugging Face cache on the host, mounted into every container |
| `LLM_IMAGE` | `vllm/vllm-openai:qwen4` | the LLM's image; a tag is followed by `update-llm.sh`, a digest (`vllm/vllm-openai@sha256:…`) pins one build |
| `LLM_MODEL_REPO` | `RadixArk/Qwen4-35B-A3B-NVFP4` | the model's Hugging Face repository |
| `LLM_SERVED_NAME` | `qwen4-35b-a3b` | the name the app host asks for (its `LLM_MODEL`) |
| `LLM_API_KEY` | empty | the key every request to the LLM must carry, the app host's `LLM_API_KEY` (`openssl rand -hex 32`); empty: none checked |
| `LLM_GPU_UTIL` | `0.62` | the LLM's share of the 121.7 GiB |
| `RERANK_GPU_UTIL`, `RERANK_KV_BYTES` | `0.09`, `2G` | the reranker's share and KV cache (`retrieval`) |
| `TABLE_READER_GPU_UTIL`, `TABLE_READER_KV_BYTES` | `0.06`, `1G` | the table reader's share and KV cache (`retrieval`) |

### 2. Weights

The containers start offline (`HF_HUB_OFFLINE=1`): the weights must be in the
cache first. The vLLM image brings the Hugging Face client, so the host needs
no Python:

```bash
set -a; . ./.env; set +a
repos="$LLM_MODEL_REPO"
[ "$COMPOSE_PROFILES" = retrieval ] && repos="$repos Qwen/Qwen3-Reranker-4B PaddlePaddle/PaddleOCR-VL"
for repo in $repos; do
  docker run --rm -e HF_HUB_DISABLE_TELEMETRY=1 -v "$HF_CACHE:/root/.cache/huggingface" \
    --entrypoint python3 "$LLM_IMAGE" \
    -c "from huggingface_hub import snapshot_download; snapshot_download('$repo')"
done
```

A gated repository needs a token: add `-e HF_TOKEN=…` for the download only.

### 3. Start

```bash
docker compose up -d
docker compose ps        # llm healthy after 1.5–3 minutes (with retrieval, then reranker and table-reader)
```

The reranker and the table reader wait for the LLM (`depends_on: service_healthy`):
the LLM measures its memory while it loads, and a model loading next to it
would distort that measurement. vLLM refuses to start when its share is not
free (`ValueError: … free memory … less than desired GPU memory utilization`):
something else holds memory, or the shares add up to more than the machine.

```bash
docker compose logs -f llm        # "OpenAI server is ready to accept requests"
H="Authorization: Bearer $LLM_API_KEY"
curl -s -H "$H" localhost:8000/v1/models | jq -r '.data[].id'   # qwen4-35b-a3b
curl -s -o /dev/null -w '%{http_code}\n' localhost:8000/v1/models   # 401 with a key set
curl -s localhost:8002/v1/models | jq -r '.data[].id'           # qwen3-reranker-4b (retrieval)
curl -s localhost:8003/v1/models | jq -r '.data[].id'           # paddleocr-vl (retrieval)
free -g                           # unified memory: ~75 GiB for the LLM, ~94 GiB with retrieval
```

The key is read by vLLM from `VLLM_API_KEY`, which the Compose file sets from
`LLM_API_KEY`. Whether a build honours it shows in the second request (401);
`update-llm.sh` checks it after every update.

`restart: unless-stopped`: the three come back after a reboot, and stay down
after `docker compose stop`.

### 4. Check

Lancy relies on three things from the LLM: answers under a JSON schema
(structured outputs), forced tool calls (the agent loop sets
`tool_choice: required`), and thinking kept out of the answer text. Each
request must pass; `update-llm.sh` runs the same three after every update.

```bash
M=qwen4-35b-a3b
H="Authorization: Bearer $LLM_API_KEY"   # harmless when no key is set

# Structured output: content parses as JSON matching the schema
curl -s localhost:8000/v1/chat/completions -H "$H" -H 'Content-Type: application/json' -d '{
  "model": "'$M'", "max_tokens": 4096,
  "messages": [{"role": "user", "content": "Name a colour and its hex code."}],
  "response_format": {"type": "json_schema", "json_schema": {"name": "c", "strict": true,
    "schema": {"type": "object", "properties": {"name": {"type": "string"}, "hex": {"type": "string"}},
               "required": ["name", "hex"], "additionalProperties": false}}}
}' | jq -r '.choices[0].message.content' | jq .

# Forced tool call: tool_calls present, arguments valid JSON
curl -s localhost:8000/v1/chat/completions -H "$H" -H 'Content-Type: application/json' -d '{
  "model": "'$M'", "max_tokens": 4096,
  "messages": [{"role": "user", "content": "Find the torque spec for M8 bolts."}],
  "tools": [{"type": "function", "function": {"name": "search", "description": "Search the documents",
    "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}}],
  "tool_choice": "required"
}' | jq '.choices[0].message.tool_calls'

# Reasoning: thinking in its own field, content clean
curl -s localhost:8000/v1/chat/completions -H "$H" -H 'Content-Type: application/json' -d '{
  "model": "'$M'", "messages": [{"role": "user", "content": "Is 391 prime?"}]
}' | jq '.choices[0].message | {content, reasoning: (.reasoning // .reasoning_content)}'
```

Thinking tokens count against `max_tokens`. The app host's
`ANSWER_MAX_TOKENS` (24576 by default) leaves room for them; a low limit cuts
answers off or leaves them empty. At Qwen4's speed (about 54 tokens/s) the
limit is about 455 s of generation, within the app host's `LLM_TIMEOUT_S`
(600 s). How much the model thinks is set on the app host with
`LLM_REASONING_EFFORT`, passed to its chat template (Qwen4: `xhigh`,
`high`, `low`, `off`); unset, the model's own default, `high` for Qwen4.

## Next to an LLM of your own

When the Spark already serves an LLM outside this Compose project (a
container of its own, such as an earlier Gemma), Lancy can use it and add
only the reranker and the table reader. The LLM needs an OpenAI-compatible
endpoint with tool calls (vLLM: `--enable-auto-tool-choice` and the model's
`--tool-call-parser`) and JSON-schema output.

**Memory:** the reranker and the table reader take 0.09 and 0.06 of the
121.7 GiB (about 18.3 GiB together), and the system needs about 20 GiB.
The own LLM's share (`--gpu-memory-utilization`) must leave that room: 0.6
or less. A container's flags are fixed when it is created, so a change means
creating it again (`docker run` with the new value).

1. **Files** and **settings** as in [Install](#install), with
   `COMPOSE_PROFILES=retrieval` and `HF_CACHE` in `.env`; the `LLM_…` lines
   are not used.
2. **Weights**: the loop of [step 2](#2-weights) with the two repositories
   only: `Qwen/Qwen3-Reranker-4B PaddlePaddle/PaddleOCR-VL`.
3. **The own LLM first**: start it, and wait until it answers:

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8000/v1/models   # 200 when ready
   free -g                                                                      # available: 25 GB or more
   ```

   A model loading next to another distorts the other's memory
   measurement, so they start one after another.
4. **The two services**, without Compose's own LLM (`--no-deps`, since both
   wait for the `llm` service otherwise):

   ```bash
   cd /srv/lancy/llm
   docker compose up -d --no-deps reranker table-reader
   docker compose ps        # both healthy after 2–3 minutes
   ```

5. **Firewall** for ports 8002 and 8003 ([Firewall](#firewall)), and the
   check from the app host:

   ```bash
   for p in 8000 8002 8003; do curl -s -o /dev/null -w "$p %{http_code}\n" http://spark.corp.example:$p/v1/models; done
   ```

On the app host, `LLM_MODEL` is the own LLM's served name (`id` in
`/v1/models`), `LLM_API_KEY` its key or empty, and for a model without
thinking levels `LLM_REASONING_EFFORT=` and `LLM_THINKING_LEVELS=` empty.
Lancy reads the model's context length from the endpoint, so a model with
another context needs no other setting.

**Reboots:** the reranker and the table reader come back by their restart
policy; the own LLM as its container is set up. If the LLM refuses to start
for lack of memory, stop the two (`docker compose stop`), start the LLM,
wait for 200, then `docker compose start`.

`update-llm.sh` updates Compose's own LLM only; the own LLM is updated as it
was set up.

## The LLM's flags

| Flag | Why |
|---|---|
| `--gpu-memory-utilization 0.62` | 75 GiB of the unified memory; the reranker and the table reader take 0.15 more |
| `--max-model-len 262144`, `--max-num-seqs 8` | the model's full context (batch analysis reads whole documents); eight requests at once, which the KV cache holds many times over |
| `--kv-cache-dtype fp8` | halves the KV cache: 3.6 million tokens in 46 GiB |
| `--enable-prefix-caching` | the system prompt and a conversation's earlier turns are computed once |
| `--speculative-config` (`mtp`, 1 token) | the model's own multi-token-prediction head drafts a token per step; measured acceptance length 1.7–1.8 of 2, about 47 tokens/s for a single answer |
| `--engram-config {"disk_offload":true}` | the model's n-gram embedding tables are offloaded instead of held in GPU memory |
| `--tool-call-parser qwen4`, `--enable-auto-tool-choice` | tool calls for the agent loop; the model may return several in one turn |
| `--reasoning-parser qwen4` | thinking goes to `reasoning`, not into `content` |
| `--structured-outputs-config` (`xgrammar`) | JSON-schema answers; `disable_any_whitespace` has no effect in this build |
| `--trust-remote-code` | the model's code ships with its checkpoint |
| `--disable-flashinfer-autotune` | skips a long autotuning pass at every start |
| `VLLM_USE_RUST_FRONTEND=1` | vLLM's Rust HTTP frontend; it logs that `--enable-auto-tool-choice` has no effect, tool calls work regardless |
| `HF_HUB_OFFLINE=1` | no network access at startup |
| `VLLM_NO_USAGE_STATS=1`, `DO_NOT_TRACK=1` | telemetry off |

Every flag is model- and build-specific: a new build that drops or renames
one stops the container at startup (`unrecognized arguments`), and
`update-llm.sh` then restores the previous build.

## Updates

`update-llm.sh` keeps the LLM on the newest build of `LLM_IMAGE` and the
newest snapshot of `LLM_MODEL_REPO`:

1. records the image and snapshot running now;
2. pulls the image and downloads the newest snapshot (both no-ops when
   nothing changed: the script then exits without touching the container);
3. recreates the LLM and waits until it is healthy (at most 20 minutes);
4. runs the three checks above inside the container;
5. on success removes the old image; on failure (no start, a check fails)
   tags the previous image back, points the model at the previous snapshot,
   recreates the LLM and exits with 1.

The served name stays `qwen4-35b-a3b`, so the app host needs no change. The
LLM is down while it reloads (2–3 minutes); answers in that window fail with
a connection error and can be asked again.

By hand:

```bash
cd /srv/lancy/llm && ./update-llm.sh
```

Weekly, with systemd (Sunday 04:00; `Persistent=true` catches up after the
machine was off). `/etc/systemd/system/lancy-llm-update.service`:

```ini
[Unit]
Description=Update Lancy's LLM to the newest image and snapshot
Wants=network-online.target docker.service
After=network-online.target docker.service

[Service]
Type=oneshot
User=lancy
WorkingDirectory=/srv/lancy/llm
ExecStart=/srv/lancy/llm/update-llm.sh
TimeoutStartSec=3h
```

`/etc/systemd/system/lancy-llm-update.timer`:

```ini
[Unit]
Description=Weekly update of Lancy's LLM

[Timer]
OnCalendar=Sun 04:00
Persistent=true

[Install]
WantedBy=timers.target
```

Adjust `User` and the paths to the files, then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now lancy-llm-update.timer
systemctl list-timers lancy-llm-update.timer       # next run
journalctl -u lancy-llm-update.service             # what each run did
```

A failed update leaves the service in `failed` state with the reason in the
journal, the previous LLM running.

**Pinning instead:** set `LLM_IMAGE` to a digest
(`docker inspect --format '{{index .RepoDigests 0}}' vllm/vllm-openai:qwen4`).
`update-llm.sh` then pulls nothing new and only follows model snapshots.

**Disk:** old images are removed after each successful update. Old model
snapshots stay in the cache (they are what a failed update goes back to);
remove the ones no longer referenced by `main` once an update has run well:

```bash
docker run --rm -v "$HF_CACHE:/root/.cache/huggingface" --entrypoint python3 "$LLM_IMAGE" -c '
from huggingface_hub import scan_cache_dir
cache = scan_cache_dir()
old = [r.commit_hash for repo in cache.repos for r in repo.revisions if not r.refs]
if old:
    cache.delete_revisions(*old).execute()
print(len(old), "old snapshots removed")'
```

**A different model** (a successor, or Gemma): new weights, new
`LLM_MODEL_REPO` and `LLM_SERVED_NAME`, and the model's own flags in the
`llm` service's `command` (parsers, speculative decoding and engram are
specific to Qwen4). On the app host, `LLM_MODEL` follows the served name:
in `.env`, or in Administration › LLM, which checks the endpoint before it
saves and needs no restart (the key stays `LLM_API_KEY` in `.env`).
Before adopting it, the golden sets measure answers and batch analysis
([eval-plan.md](../eval-plan.md)).

## Tested models

Measured on the DMS golden set (answers) and the batch set, three runs each
([eval-plan.md](../eval-plan.md)):

| Model | Result | Answers correct | Batch correct | Generate (median) |
|---|---|---|---|---|
| Qwen4-35B-A3B (NVFP4) | Good, in use | 0.99 | 1.00 | ~26.5 s |
| Gemma 4 26B | OK | 0.93–0.95 | 0.96–0.97 | 5–9 s |
| Mistral 5 Nano (NemoChonk Nano 95B-A7B, preview) | tbd: vLLM on the GB10 needs patches | — | — | — |

## Firewall

The LLM checks its API key when `LLM_API_KEY` is set; the reranker and the
table reader (profile `retrieval`) check none. Open the ports to the app host
only, whichever of them run; port 8000 too, as the key is one line of defence
and the firewall another (here with `ufw`; `10.0.0.20` stands for the app
host's address):

```bash
sudo ufw allow from 10.0.0.20 to any port 8000,8002,8003 proto tcp
sudo ufw deny 8000,8002,8003/tcp
sudo ufw allow OpenSSH
sudo ufw enable
sudo ufw status numbered
```

Docker publishes ports through its own iptables rules, which bypass `ufw`'s
filter for forwarded traffic. Either bind the ports to the address facing
the app host (`ports: ["10.0.0.10:8000:8000"]` in `compose.yaml`, the Spark's
own address), or add the rule to Docker's `DOCKER-USER` chain:

```bash
sudo iptables -I DOCKER-USER -p tcp -m multiport --dports 8000,8002,8003 ! -s 10.0.0.20 -j DROP
```

(made permanent with `iptables-persistent` or the host's firewall service).

## Operations

```bash
docker compose ps                    # state and health
docker stats --no-stream             # memory per container
docker compose logs -f llm           # one service's log
docker compose restart reranker      # one service
docker compose stop                  # all three, stay down across reboots
docker compose up -d                 # back
```

| Symptom | Cause |
|---|---|
| A container exits at once, log `unrecognized arguments` | a flag the image does not know (after a manual image change) |
| `less than desired GPU memory utilization` | its share is not free: another process, or the shares exceed the machine |
| `Maximum concurrency … < 1x` at startup | the KV cache cannot hold one request of `--max-model-len`: raise the share or lower the length |
| Answers end empty or cut off on the app host | thinking used up `max_tokens`: raise `ANSWER_MAX_TOKENS` there |
| The app host times out on long rewrites | its `LLM_TIMEOUT_S` (600 s) bounds the wait between streamed chunks; a model loading or overloaded |

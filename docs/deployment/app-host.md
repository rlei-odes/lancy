# App host

The app host runs Lancy itself
([`deploy/app/compose.yaml`](../../deploy/app/compose.yaml)):

| Service | Image | Role | GPU |
|---|---|---|---|
| `caddy` | `caddy:2.11.9` | TLS, the only published ports (80, 443); `/api/*` to the API, the rest to the frontend | |
| `frontend` | `ghcr.io/rlei-odes/lancy-frontend` | Next.js server: login, chat, Explorer, batch, administration | |
| `api` | `ghcr.io/rlei-odes/lancy-backend` | the HTTP API; the only process on the app database | |
| `worker` | the same image, `python -m lancy.worker` | parses and indexes pushed documents (Docling) | ~3 GB |
| `opensearch` | `opensearchproject/opensearch:3.10.1` | the search index | |
| `embedder` | vLLM, pinned digest | Qwen3-Embedding-4B (bf16): queries and ingest | ~10.7 GiB |
| `reranker` | vLLM, pinned digest | Qwen3-Reranker-4B (bf16), profile `local-models` | ~10.5 GiB |
| `table-reader` | vLLM, pinned digest | PaddleOCR-VL, profile `local-models` | ~7 GiB |

Which of the models run here depends on the layout: all of them on a GPU of
40 GB or more ([single host](layout-single-host.md)), the embedder only on a
20 GB GPU, with the reranker and the table reader on the LLM host
([20 GB GPU](layout-20gb-gpu.md)). The LLM runs elsewhere
([LLM host](llm-host.md)). This guide is the same for both layouts; the
layout pages give the settings that differ.

## Prerequisites

- **Linux**, x86-64 or ARM64, 64 GB RAM, about 200 GB of disk for images, the
  index and pushed files (2.5 million chunks: ~30 GB of vectors and text in
  OpenSearch, plus the originals).
- **NVIDIA GPU** as the layout needs (40–48 GB for a single host, 20 GB with
  the split) and driver **580 or newer**: the vLLM build is compiled for
  CUDA 13.2 and runs on 580 (CUDA 13.0) through CUDA's minor-version
  compatibility. Check what is free:

  ```bash
  nvidia-smi --query-gpu=name,memory.total,memory.used,driver_version --format=csv
  ```

- **Docker Engine with Compose v2** and the **NVIDIA Container Toolkit**:

  ```bash
  # Docker from the distribution's packages, e.g. Ubuntu:
  sudo apt install -y docker.io docker-compose-v2
  sudo usermod -aG docker "$USER"                   # then log in again
  # NVIDIA Container Toolkit: the apt repository and package from
  # https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html
  sudo nvidia-ctk runtime configure --runtime=docker
  sudo systemctl restart docker
  docker run --rm --gpus all ubuntu nvidia-smi      # lists the GPU
  ```

- **The GPU to itself:** other processes on the card (a local Ollama, a
  desktop session) take from the models' shares. Stop and disable them
  (`sudo systemctl disable --now ollama`); `nvidia-smi` lists what runs.
- **Ports 80 and 443 free:** Lancy's Caddy serves them. A web server already
  on the host (a Caddy or nginx for an earlier service) is stopped and
  disabled; its certificate for the same name can be reused (step 2).

- **OpenSearch's memory maps** (once, survives reboots):

  ```bash
  echo 'vm.max_map_count=262144' | sudo tee /etc/sysctl.d/99-opensearch.conf
  sudo sysctl --system
  ```

- **Network:** the app host reaches the LLM host on port 8000 (with the
  20 GB layout also 8002 and 8003);
  users and the DMS reach the app host on 443 (and 80, which Caddy redirects).
  Pulling the images needs access to `ghcr.io` and Docker Hub; running does
  not.
- **A DNS name** for Lancy (`lancy.corp.example`) and a TLS certificate for it.

## Install

All commands as a user in the `docker` group. The paths assume `/srv/lancy`:
`app/` with the Compose files, settings and data, `hf-cache/` with the model
weights. Nothing depends on that path except `HF_CACHE` in `.env`.

### 1. Files

The images come from GHCR; the host needs only four files of the release,
from its tag:

```bash
sudo mkdir -p /srv/lancy/app /srv/lancy/hf-cache && sudo chown -R "$USER" /srv/lancy
cd /srv/lancy/app
V=v0.11.0   # the release (x-release-please-version)
B=https://raw.githubusercontent.com/rlei-odes/lancy/$V/deploy/app
for f in compose.yaml Caddyfile .env.example qwen3_reranker.jinja; do curl -fsSLO "$B/$f"; done
cp .env.example .env && chmod 600 .env
mkdir -p data certs
sudo chown 1000:1000 data      # the backend runs as UID 1000 (LANCY_UID)
```

`.env` and `.env.example` start with a dot: `ls -la` lists them.

`data/` holds the app database, the pushed files and the parse cache. The API
and the worker run as `LANCY_UID` (1000); if the host's user that should own
`data/` has another UID (`id -u`), set `LANCY_UID` in `.env` and `chown`
`data/` to that UID.

A clone of the repository (`git clone`, `git checkout $V`, then
`deploy/app/`) works the same way, and is needed only to build the images
yourself (step 5).

### 2. Certificate

<a id="certificate"></a>Put the certificate for `LANCY_HOST`, its chain
included, and its key into `certs/`:

```
certs/lancy.crt     # certificate, then the intermediate certificates
certs/lancy.key
certs/ldap-ca.pem   # CA of the domain controllers' certificates (LDAPS)
```

A certificate a web server on the host already serves for the same name is
copied under these names (e.g. from `/etc/caddy/certs/`). Check it:

```bash
openssl x509 -in certs/lancy.crt -noout -subject -enddate -ext subjectAltName
```

`ldap-ca.pem` is the company CA that issued the domain controllers'
certificates (Active Directory Certificate Services), in PEM: the text from
`-----BEGIN CERTIFICATE-----`. On a Windows PC in the domain: "Manage
computer certificates" › Trusted Root Certification Authorities › the CA ›
Export › "Base-64 encoded X.509". A binary (DER) file is converted with
`openssl x509 -inform der -in ca.cer -out certs/ldap-ca.pem`. It can also be
pasted later in the administration (Administration › Login), and
`LDAP_CA_FILE` left out until then: a file named there that does not exist
stops the API.

[`Caddyfile`](../../deploy/app/Caddyfile) uses `lancy.crt` and `lancy.key`.
For a name with public DNS, remove the `tls` line and Caddy obtains a
certificate from Let's Encrypt; for a trial, `tls internal` issues one from
Caddy's own CA (browsers warn until that CA is trusted). `certs/` is not part
of the repository.

### 3. Weights

The models and the backend's chunker start offline from the Hugging Face
cache (`HF_CACHE`). Fill it once: the embedder always, the reranker and the
table reader for a single host.

```bash
for repo in Qwen/Qwen3-Embedding-4B Qwen/Qwen3-Reranker-4B PaddlePaddle/PaddleOCR-VL; do   # 20 GB layout: the first only
  docker run --rm -e HF_HUB_DISABLE_TELEMETRY=1 -v /srv/lancy/hf-cache:/root/.cache/huggingface \
    --entrypoint python3 \
    vllm/vllm-openai@sha256:626d4b152473e627bf5e90e91e4e37a654e9e3701c27926e89acec55a6cc3c56 \
    -c "from huggingface_hub import snapshot_download; snapshot_download('$repo')"
done
```

### 4. Settings

Edit `.env` ([`deploy/app/.env.example`](../../deploy/app/.env.example)).
Compose reads it and passes it to the API and the worker; every setting of
[`backend/src/lancy/config.py`](../../backend/src/lancy/config.py) can be set
there. `compose.yaml` fixes the ones that name this host's own services
(OpenSearch, embedder, API, data paths).

| Variable | Example | Meaning |
|---|---|---|
| `LANCY_HOST` | `lancy.corp.example` | the name users open; the certificate's name |
| `PUBLIC_URL` | `https://lancy.corp.example` | where an OpenID Connect login returns to |
| `HF_CACHE` | `/srv/lancy/hf-cache` | Hugging Face cache (step 3) |
| `LANCY_VERSION` | `0.10` | the release of the backend and frontend images: a minor version receives its patches with each pull |
| `LANCY_UID` | `1000` | owner of `data/`; the API and the worker run as this UID |
| `OPENSEARCH_HEAP`, `OPENSEARCH_MEM_LIMIT` | `12g`, `32g` | OpenSearch's heap, and its container's limit (heap, k-NN vectors, file cache) |
| `COMPOSE_PROFILES` | `local-models` or empty | the layout: reranker and table reader here, or on the LLM host |
| `EMBED_GPU_UTIL`, `RERANK_GPU_UTIL`, `TABLE_READER_GPU_UTIL` | per layout | each model's share of the whole GPU, which must be free when it starts |
| `EMBED_KV_BYTES` | `2G` | the embedder's KV cache |
| `RERANK_URL`, `TABLE_VLM_BASE_URL` | per layout | `http://reranker:8000/v1/rerank` and `http://table-reader:8000/v1` here, or the LLM host's ports 8002 and 8003 |
| `LLM_BASE_URL`, `LLM_MODEL` | `http://spark.corp.example:8000/v1`, `qwen4-35b-a3b` | the LLM and its served name; Administration › LLM checks and changes them (and the thinking settings) at runtime, over these |
| `LLM_API_KEY` | the LLM host's `LLM_API_KEY` | sent as Bearer token to the LLM; empty when it checks none |
| `LLM_REASONING_EFFORT`, `LLM_THINKING_LEVELS` | `low`, `off,low,high` | the thinking level answers use, and those a person may choose, as the model's chat template names them; both empty for a model without thinking levels (Gemma 4), which hides the choice |
| `WORKER_TOKEN` | `openssl rand -hex 32` | shared by API and worker; without it the worker is refused |
| `LOGIN_METHOD` | `ldap` or `oidc` | how users log in (the administration can change it later) |
| `ADMIN_GROUP` | `CN=Lancy-Admins,OU=Groups,DC=corp,DC=example` | members are admins |
| `LDAP_URL`, `LDAP_CA_FILE`, `LDAP_BIND_TEMPLATE`, `LDAP_BASE_DN`, `LDAP_USER_ATTRIBUTE`, `LDAP_DISPLAY_NAME_ATTRIBUTE` | see `.env.example` | LDAPS against Active Directory; a CA file that does not exist stops the API at start. The user is searched by what they type: with `sAMAccountName` the short name and a template `{username}@<UPN suffix>`; with `userPrincipalName` the whole UPN and the template `{username}` ([LDAP login](#ldap-login)) |
| `LDAP_SEARCH_BIND_DN`, `LDAP_SEARCH_BIND_PASSWORD` | a read-only service account | optional: the directory's groups to choose from when granting a KB |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`, `OIDC_ADMIN_GROUP`, `OIDC_CA_FILE` | see `.env.example` | OpenID Connect (Keycloak, Entra ID); redirect URI `{PUBLIC_URL}/api/v1/auth/oidc/callback` |
| `LOCAL_LOGIN` | `false` | local accounts; only for setting up |
| `MAX_UPLOAD_MB` | `200` | the largest pushed file; Caddy allows 210 MB on `/api` |

Settings with defaults that fit this layout and need no entry: the index name,
chunk size, PDF backend (pypdfium2), the table reader on (`TABLE_VLM=true`),
`ANSWER_MAX_TOKENS=24576` (room for the LLM's thinking), `LLM_TIMEOUT_S=600`,
`COOKIE_SECURE=true`.

### 5. Images

```bash
docker compose pull
```

The backend and frontend images come from GHCR, public, for x86-64 and
ARM64, at `LANCY_VERSION`; the others from Docker Hub. The backend holds the
CUDA build of PyTorch and Docling's models (about 14 GB unpacked); the
frontend is about 300 MB. Each release's images are signed (keyless, with
cosign) and carry an SBOM; to check the signature:

```bash
cosign verify ghcr.io/rlei-odes/lancy-backend:0.10 \
  --certificate-identity-regexp '^https://github.com/rlei-odes/lancy/\.github/workflows/release\.yml@' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

`docker compose build`, in a clone of the repository (`deploy/app/`), builds
both images from the source instead, under
the same names (15–30 minutes the first time; it needs internet access for
the Python and npm packages, Docling's models and the frontend's fonts).

### 6. First admin

With `LOGIN_METHOD=ldap` (or `oidc`) and `ADMIN_GROUP` set, the members of
that group are admins from their first login: no local account is needed.

To set up through the browser first (the login settings at `/setup`, before
the directory is configured), create a local admin while the API is not
running (Turso locks the database per process):

```bash
docker compose run --rm -e LOCAL_LOGIN=true api python -m lancy.auth add-user admin --admin
# asks for the password
```

and set `LOCAL_LOGIN=true` until the directory login works; then back to
`false` and `docker compose up -d`.

### 7. Start

```bash
docker compose up -d
docker compose ps              # all healthy after 2–5 minutes (the models load one after another)
```

Order: OpenSearch and the embedder (then the reranker and the table reader,
with `local-models`), then the API (it creates the index and
its search pipelines on first start), then the worker and the frontend, then
Caddy. Then:

```bash
curl -sI https://lancy.corp.example/login | head -1          # the frontend through Caddy: 200
docker compose exec api python -c "import urllib.request as u; print(u.urlopen('http://localhost:8090/healthz').read())"   # {"status":"ok"}
docker compose logs api | grep -i -E 'error|startup complete'
docker compose exec api python -c "import urllib.request as u; print(u.urlopen('$(grep ^LLM_BASE_URL .env | cut -d= -f2)/models').read()[:200])"
```

The API's `/healthz` is not under `/api`, so Caddy does not publish it; the
last line checks that the API reaches the LLM host. Open
`https://lancy.corp.example`, log in as an admin, and in the administration:

1. **Knowledge bases**: create one per document area and grant it the
   directory groups whose members may read it.
2. **API tokens**: one for the DMS (or its middleware) with the scope
   `documents:write` (and `documents:read` to reconcile), limited to its KBs.
3. **Filters** per KB: the metadata fields offered as filters and those a
   push must carry.

## Pushing documents

The DMS pushes each document version with its metadata to
`PUT /api/v1/kbs/{kb}/documents/{doc_id}/revisions/{revision}/versions/{version}`
(PDF, DOCX, XLSX, PPTX, ODT, ODS, ODP, EML, MD, TXT), with the API token as
Bearer token. The worker indexes it; the job's state is at
`GET /api/v1/kbs/{kb}/documents`. The API in full, with a sync job's steps:
[../intake-api.md](../intake-api.md). A starting point for a connector, in
the repository: [examples/push_document.py](../../examples/push_document.py)
(`uv run examples/push_document.py --help`).

## Originals from a DMS

By default a KB keeps every pushed file: the citation viewer shows it, a
re-index reads it. A KB can instead fetch its originals from the DMS when
they are needed, so the files are not kept twice
([ADR 0003](../adr/0003-originals-from-the-dms.md)). The DMS's download is
configured as a request template:

1. Copy [examples/document-sources.yaml](../../examples/document-sources.yaml)
   to `certs/document-sources.yaml` and keep the source for your DMS (the
   example has PRO.FILE and a REST DMS with a token). Credentials are not in
   the file: it names the environment variables that hold them.
2. In `.env`, the file as the containers see it, and the credentials:
   ```
   DOCUMENT_SOURCES=/app/certs/document-sources.yaml
   DMS_USERNAME=svc.lancy
   DMS_PASSWORD=...
   ```
   Use a read-only account of its own: what it can see, Lancy can fetch.
3. `docker compose up -d api worker`. A source file that cannot be used (an
   unknown placeholder, a credential variable not set, credentials over
   plain `http://` without `allow_http: true`) stops the API at its start,
   with the reason in its log.
4. Check the source with one file, by its reference in the DMS:
   ```bash
   docker compose exec api python -m lancy.originals check <source> <source_ref>
   ```
   It prints the file's size and SHA-256. A 401 is not retried, so a wrong
   password does not lock the account.
5. Choose the source for a KB: **Administration → Knowledge bases →
   Originals**.

From then on, a push to that KB that carries `source_ref` (the DMS's
reference of exactly that file, [intake API](../intake-api.md#originals-from-the-dms))
has its file kept only until it is indexed, then in the originals cache
(`data/originals`; `ORIGINALS_CACHE_DAYS`, `ORIGINALS_CACHE_MAX_GB`), and
fetched from the DMS when it is next needed and no longer cached. A fetched
file must be byte for byte the pushed one, or it is not shown. Pushes
without a reference, and versions pushed before, keep their files.
**Administration → Originals** shows the sources, the cache and its use per
KB, and can empty it; fetches that failed are in the event log (kind
"Original").

The host needs a network path to the DMS for this (PRO.FILE: the AppServer,
port 80 until it has HTTPS).

## Upgrades

Within a minor version (`LANCY_VERSION=0.10`), a pull brings the latest
patch:

```bash
cd /srv/lancy/app
docker compose pull
docker compose up -d           # recreates what changed
```

To the next minor version, fetch the new release's files (`.env`, `certs/`
and `data/` stay), compare its `.env.example` with your `.env` for new
settings, and set `LANCY_VERSION`:

```bash
cd /srv/lancy/app
V=v0.11.0                      # the next release
B=https://raw.githubusercontent.com/rlei-odes/lancy/$V/deploy/app
for f in compose.yaml Caddyfile .env.example qwen3_reranker.jinja; do curl -fsSLO "$B/$f"; done
diff .env.example .env         # new settings show as lines only in .env.example
sed -i 's/^LANCY_VERSION=.*/LANCY_VERSION=0.11/' .env
docker compose pull
docker compose up -d
```

With a clone instead: `git fetch --tags`, `git checkout $V`, then the same in
`deploy/app/`.

An upgrade pulls only the image layers that changed, usually Lancy's code:
PyTorch and the NVIDIA libraries are a layer of their own that changes only
with them.

The app database's schema is migrated by the API at start (new columns are
added; nothing is removed). The release notes name anything beyond that, such
as a new setting or documents to index again; a change of the embedder means a
full re-embed.

The LLM host's files are fetched the same way when a release changes its
Compose file; the LLM itself follows its image
([LLM host: updates](llm-host.md#updates)).

## Backups

<a id="backups"></a>

```bash
cd /srv/lancy/app

# App database, pushed files, configuration: a consistent copy with the API stopped
docker compose stop api worker
tar czf /backup/lancy-$(date +%F).tgz data/lancy.db data/intake .env certs
docker compose start api worker

# Search index: the volume, with OpenSearch stopped
docker compose stop api worker opensearch
docker run --rm -v lancy_opensearch_data:/v:ro -v /backup:/b alpine \
  tar czf /b/lancy-opensearch-$(date +%F).tgz -C /v .
docker compose up -d
```

Restore: stop everything, unpack the archives into `data/` and into the
emptied volume, `docker compose up -d`. The parse cache (`data/parsed`) is
rebuilt as documents are indexed again and is left out of the backup.

## Operations

```bash
docker compose ps                        # state and health
docker compose logs -f worker            # ingest
docker compose logs -f api               # requests
nvidia-smi                               # GPU memory per process; the worker's ~3 GB only while parsing
docker compose restart api
docker compose down                      # stop and remove the containers (data and volumes stay)
docker compose up -d api worker          # after a change to .env
docker compose exec api env | grep LDAP  # settings as the API sees them
```

**Reboots:** every service has `restart: unless-stopped`, so Docker starts
them at boot (with `docker.service` enabled, `systemctl is-enabled docker`)
and a plain reboot needs no `docker compose down` first. At boot Docker
starts them all at once, not in Compose's order: check `docker compose ps`
after the first reboot. `docker compose stop` keeps them down across
reboots.

| Symptom | Cause |
|---|---|
| A model exits, `less than desired GPU memory utilization` | its share of the GPU is not free: other processes on it, or the shares add up to more than the card |
| Answers fail with HTTP 401 | `LLM_API_KEY` differs from the LLM host's |
| `api` does not start, log names a CA file | `LDAP_CA_FILE` or `OIDC_CA_FILE` points to a file that is not in `certs/` |
| Answers fail with a connection error | the LLM host is down, reloading (`update-llm.sh`), or its firewall does not admit this host |
| Searches fail, ingest works | the reranker is unreachable (`RERANK_URL`) |
| PDFs end in `error` at the table step | the table reader is unreachable (`TABLE_VLM_BASE_URL`) |
| A push answers 413 | larger than `MAX_UPLOAD_MB`, or Caddy's `max_size` |
| Worker logs CUDA out of memory | the GPU is full: something besides the embedder and the worker uses it |
| OpenSearch exits, `max virtual memory areas vm.max_map_count` | the sysctl from the prerequisites is missing |

### LDAP login

The login page tells two failures apart; the API log names the cause
(`docker compose logs api | grep -i login`):

| Login page | API log | Cause |
|---|---|---|
| "directory not reachable" | `directory not reachable: …` | the connection or its certificate: `LDAP_URL`'s host name must be a name in the domain controller's certificate (not an IP address), and `ldap-ca.pem` the CA that issued it |
| "wrong user name or password" | `the directory refused the bind as …` | `LDAP_BIND_TEMPLATE` (`{username}@` and the UPN suffix, which can differ from the AD domain), or the password |
| "wrong user name or password" | `0 directory entries match (…) under …` | the bind worked, the user's entry was not found: `LDAP_BASE_DN` (the `DC=` parts of the user's DN; on Windows `whoami /fqdn`), or `LDAP_USER_ATTRIBUTE` against what the user types. With `sAMAccountName` users type their short name (`whoami` after the backslash); with `userPrincipalName` the whole UPN, and the template is `{username}` alone |

Logged in but not an admin: `ADMIN_GROUP` is compared with the user's
direct groups (`memberOf`) as full DNs, case aside; membership through a
nested group does not count. Logged in, open `/api/v1/auth/me`: its `groups`
are the user's groups as Lancy reads them, so the admin group's DN can be
copied from there. Admin rights are set at each login: log out and in again
after a change.

The administration's login page (Administration › Login) tests the same
settings step by step, without a user and with a test login, once someone
can log in as an admin.

**Lookup account:** granting a KB to groups offers the groups Lancy has seen
at logins; with a lookup account it offers every group of the directory. Set
`LDAP_SEARCH_BIND_DN` (the service account's DN, or its UPN with Active
Directory) and `LDAP_SEARCH_BIND_PASSWORD` in `.env`, then
`docker compose up -d api worker`. The account needs only read access.

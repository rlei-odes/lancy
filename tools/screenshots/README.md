# Screenshots

Screenshots of Lancy for the website and presentations, taken with Playwright from a demo
instance that holds only the synthetic corpora of the eval. [features.md](features.md) lists the
features, who benefits from each, and the screenshot that shows it.

The process is reproducible from an empty demo: the same documents, questions and settings each
time. The answers are the LLM's, so their wording varies from run to run.

## What it needs

- The development services on the GPU machine (`deploy/dev`: OpenSearch, embedder, reranker,
  table reader) and the LLM, as for the development instance
  ([docs/development.md](../../docs/development.md)).
- The LDAP test directory (`deploy/dev/ldap-test`) with its users: Anna Muster (`anna`, group
  `qm`) asks the questions, Carla Admin (`carla`, `lancy-admins`) sets up and shows the
  administration. Its password goes into `DEMO_PASSWORD`; its CA file is
  `backend/data/ldap-test-ca.pem`, as for the development instance.
- The backend's virtual environment (`backend/.venv`) and the frontend's `node_modules`.

## Steps

```
cd tools/screenshots
cp demo.env.example demo.env    # optional: the GPU machine by IP, a shared parse cache
./demo.sh start                 # API on 8091, frontend on 3001, index lancy-demo
DEMO_PASSWORD=… ../../backend/.venv/bin/python seed.py    # 45–55 minutes
npm ci && npm run install-browser
DEMO_PASSWORD=… npm run shots
SHOTS=chat,probe DEMO_PASSWORD=… npm run shots             # only these
./demo.sh stop
./demo.sh reset                 # deletes the demo's index and data
```

- `demo.sh` runs a second Lancy beside the development instance: its own API, worker and a
  production build of the frontend, its own app database, intake and parse cache in
  `out/demo/`, its own OpenSearch index. The development instance and its knowledge bases are
  not touched, and nothing of them shows in the screenshots.
- `seed.py` sets the demo up as an admin would and fills it as a user would: the knowledge bases
  *Machine documentation* (the DMS corpus) and *Safety data sheets*, granted to the directory
  groups, every document pushed through the intake API with its metadata; filters, an API
  token; then Anna's conversations, each question answered in full before the next is asked:
  single questions (one in agent mode, one under a filter, one with superseded revisions, one
  the documents cannot answer) and four-turn follow-up chains from
  `eval/golden/dms-followups.yaml`; two batch analyses, run to the end; finally the knowledge
  base *Parts and projects* with the parts, customers, ERP events and documents of
  `synthetic_entities_dataset/`, a few more events for the timeline, sales figures shown, and the
  context briefs written in English at once. It writes the
  IDs the screenshots open to `out/demo/seed.json`, and adds nothing that is there already when
  run again.
- `shots.mjs` takes one screenshot per feature into `out/features/<name>.png`, cropped to the
  part that shows it, light, at twice the pixel density; the website's highlights also whole,
  light and dark, into `out/website/<name>-light.png` and `-dark.png`, for the website to show the
  one matching its visitor's colour scheme. Each shot is defined by its user, page, the steps that
  bring the page into the state shown (a citation clicked, a menu open, a probe run) and the part
  cropped.

`out/` is not tracked.

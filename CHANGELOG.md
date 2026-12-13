# Changelog

## [0.8.1](https://github.com/rlei-odes/lancy-next/compare/v0.8.0...v0.8.1) (2026-12-13)


### Bug Fixes

* **backend:** guard chat stream concurrency and duplicate stop requests ([7b65556](https://github.com/rlei-odes/lancy-next/commit/7b65556bb5969a91f42e525155edf3b4f1889f3b))
* **backend:** verify KB intake folder stays under INTAKE_DIR before deletion ([3157c15](https://github.com/rlei-odes/lancy-next/commit/3157c15b06d813f8fa8e76ee2c1d1d3f580c86cb))
* **config:** pin release-please-action to a commit SHA ([c5968c9](https://github.com/rlei-odes/lancy-next/commit/c5968c91c247ddf1eca344444edd93e30c6922a9))
* **deploy:** add security response headers to Caddyfile ([5d57ac8](https://github.com/rlei-odes/lancy-next/commit/5d57ac8d57a150c9cd6c53d622c7b8ac3811b626))
* **deploy:** align frontend Dockerfile with Node 24 ([9a5befc](https://github.com/rlei-odes/lancy-next/commit/9a5befc5a63b427f23a5e67fa25d281312f178a5))
* **deploy:** pass repo as argv to python in update-llm.sh ([a7534e9](https://github.com/rlei-odes/lancy-next/commit/a7534e9fe907dd655ed113216002368eddaad00d))
* **frontend:** disable stop button while stopping an answer ([78896ae](https://github.com/rlei-odes/lancy-next/commit/78896aeea4b3a9d3a22d7785446512f6d2865258))
* **ingest:** avoid over-counting reindex jobs and preserve delete_previous on retitle ([784c928](https://github.com/rlei-odes/lancy-next/commit/784c928a1ecf12751cb7c626c121e4e55663b5ac))
* **ingest:** preserve write error when chunk rollback fails ([d5ea635](https://github.com/rlei-odes/lancy-next/commit/d5ea63591eb4576e64b5fb232450c79b3069a1b8))
* **ingest:** set updated_at explicitly in mark_indexed ([37f8a8e](https://github.com/rlei-odes/lancy-next/commit/37f8a8e33babc1bd142419e4124825a125cbd70c))

## [0.8.0](https://github.com/rlei-odes/lancy-next/compare/v0.7.0...v0.8.0) (2026-12-13)


### Features

* **backend:** admin password reset for local accounts and KB deletion ([1fc8446](https://github.com/rlei-odes/lancy-next/commit/1fc8446b24195d4e2db3f5762090e5b2c7699d39))
* **backend:** API key for the LLM endpoint (LLM_API_KEY) ([0ad78c6](https://github.com/rlei-odes/lancy-next/commit/0ad78c6c354fb93b8a6513775fb10ba36f97fe59))
* **backend:** record failed answers, keep replies that are not valid JSON ([d20ad62](https://github.com/rlei-odes/lancy-next/commit/d20ad626a6e8bb6a2a65c39edf18edc87290fa4f))
* **config:** Qwen4-35B-A3B as the LLM, measured against Gemma on the golden sets ([31ca58a](https://github.com/rlei-odes/lancy-next/commit/31ca58aef9e7bd1ec2460648c3b62dc71a035340))
* **deploy:** production Compose files for LLM and app host, frontend image, deployment guide ([c6c7fc8](https://github.com/rlei-odes/lancy-next/commit/c6c7fc8c116cadce2158e75407c22403a394ddad))
* **frontend:** sidebar lists scroll without a visible scrollbar ([165f315](https://github.com/rlei-odes/lancy-next/commit/165f3154c9594c30443c81c3bbb27a8465c4a77d))
* **frontend:** stop a running answer, recorded as stopped with its claims so far ([7d00e11](https://github.com/rlei-odes/lancy-next/commit/7d00e115fc78e33b1521fce9e8e48b7ddf3c6c32))
* **ingest:** intake lists filtered by status, current and change time, sorted and cursor-paged ([94ad3c4](https://github.com/rlei-odes/lancy-next/commit/94ad3c444b9acc6c88cb69de8072791cc72db62d))
* **ingest:** parser upgrade check, snapshot and diff of a sample's chunks ([a4a2461](https://github.com/rlei-odes/lancy-next/commit/a4a24613b75bc30a2cb3aaf08ff38cf3f5e41fb3))
* **ingest:** quality checks per document, stored on the version and shown as warnings ([b41ecd9](https://github.com/rlei-odes/lancy-next/commit/b41ecd9ff07b6d8ba6a259c978ae54837bd88e46))
* **ingest:** re-index stale or all versions from stored files; a document's chunks are replaced, never duplicated ([f1b3112](https://github.com/rlei-odes/lancy-next/commit/f1b31121a05af42135c0502374c15735af696274))
* **ingest:** the same file with new metadata updates the metadata without indexing again ([6947fb3](https://github.com/rlei-odes/lancy-next/commit/6947fb3fb99f7c3b88f0fb295a7b336931df5b1e))
* **retrieval:** one file under several document IDs is indexed for each and shown once in search ([958add4](https://github.com/rlei-odes/lancy-next/commit/958add4cac4c13e839aaef592574ae2c4b3c8f5d))
* **retrieval:** the DMS title names the document in search, embeddings and prompts; DMS link with configurable schemes ([a275639](https://github.com/rlei-odes/lancy-next/commit/a275639063821f645240ccf1500b8d6389d09061))

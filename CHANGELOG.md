# Changelog

## [0.15.0](https://github.com/rlei-odes/lancy/compare/v0.14.0...v0.15.0) (2026-12-31)


### Features

* **frontend:** hidden paper theme, light grey with quotes in yellow ([fcbd259](https://github.com/rlei-odes/lancy/commit/fcbd2599fe724e652fbc5002eda4613f931115db))

## [0.14.0](https://github.com/rlei-odes/lancy/compare/v0.13.0...v0.14.0) (2026-12-31)


### Features

* **backend,frontend:** object timeline with net quantities, ERP event types, optional sales figures and objects in search ([e9d12e7](https://github.com/rlei-odes/lancy/commit/e9d12e7d8dbd2f5427ee2283bc1d753bf2cfe5bb))
* **docs:** screenshots of the object timeline, objects in search and ERP settings ([7c61c6a](https://github.com/rlei-odes/lancy/commit/7c61c6abcf4eed7348b6c03aefa98db72aadd9ec))
* **frontend:** citations turn red when their quote is not in the source ([4008236](https://github.com/rlei-odes/lancy/commit/40082368369b07a3a79440c4f1185449ace930a1))


### Bug Fixes

* **backend:** count only ERP events in object suggestions, take search objects from the best documents ([3c56486](https://github.com/rlei-odes/lancy/commit/3c564864d86c37ae5f813f03287123e594415a1b))

## [0.13.0](https://github.com/rlei-odes/lancy/compare/v0.12.0...v0.13.0) (2026-12-26)


### Features

* **admin:** add entity type create/edit form with example-driven regex helper ([46ad85d](https://github.com/rlei-odes/lancy/commit/46ad85d8d7126355101e697f70584bd54a7f7c5c))
* **admin:** reorganize Admin navigation, add Entities overview with delete, and extract Job settings page ([679606f](https://github.com/rlei-odes/lancy/commit/679606f56092c65cbf08f91154684943ce645b2b))
* **admin:** standardize Name -&gt; ID auto-slugification across forms and log entity graph follow-ups ([c36a7b1](https://github.com/rlei-odes/lancy/commit/c36a7b12bc24bcfdfa79f6d18ec487eec2512de5))
* **backend,frontend:** add @-mention entity scope, entity-filtered retrieval and timeline view ([e574d5b](https://github.com/rlei-odes/lancy/commit/e574d5b3a25bb7801f5eed06ff3a475fbbbc3873))
* **backend,frontend:** add entity timeline queue and admin night window ([cc42317](https://github.com/rlei-odes/lancy/commit/cc42317ab258836a77be1d6d7412d0d91399fe76))
* **backend,frontend:** route document intake into night window and align Queue tab UI ([226bf97](https://github.com/rlei-odes/lancy/commit/226bf978defe3acfef87962b38fb7bef98b7307e))
* **backend:** add master-data entity schema, token scopes and push API ([50d6c16](https://github.com/rlei-odes/lancy/commit/50d6c167dd98963e4ff074d663d6cbf0bc6a5001))
* **backend:** add overnight LLM entity event extraction and context briefs ([1aaad98](https://github.com/rlei-odes/lancy/commit/1aaad987913f5f943ce751db4ed18bff4c4d4cf1))
* **entities:** add configurable language setting for overnight context briefs ([f2cfeba](https://github.com/rlei-odes/lancy/commit/f2cfebab44859ea28a766e4f435ef76df9e8d5e7))
* **entities:** generate and render context briefs as structured Markdown ([071eb96](https://github.com/rlei-odes/lancy/commit/071eb968179dc52cecd16ac4453e933ae201458f))
* **entities:** seed entity context into agent, fix structured Markdown briefs, add Admin metadata mapping UI and API guide ([771f337](https://github.com/rlei-odes/lancy/commit/771f337b19abcd7a6f8d3530b5eae2008e34551c))
* **eval:** evaluation set for graph object set feature ([2568054](https://github.com/rlei-odes/lancy/commit/2568054fe203a9ce2cdcf8aa72d6c4055514730e))
* **eval:** push the synthetic entity dataset and check its links ([ab934b2](https://github.com/rlei-odes/lancy/commit/ab934b290e013eb2b20a9574e4c89efc5341e938))
* **eval:** synthetic master data, ERP events and documents for entity linking ([9b9c58c](https://github.com/rlei-odes/lancy/commit/9b9c58cfa634f0c83a157a1a4134a955300b731b))
* **frontend:** remember last selected knowledge base across navigation ([1eab99f](https://github.com/rlei-odes/lancy/commit/1eab99fbebd0481b6ea10f1da8ff367094511bdf))
* **frontend:** short citations in answers, file names as a choice ([c2d7e49](https://github.com/rlei-odes/lancy/commit/c2d7e497520db93b5396908b8aa2ac2a91c1ff26))
* **llm:** pass current ISO date in answer, agent, open follow-up and summary prompts ([3b8dc83](https://github.com/rlei-odes/lancy/commit/3b8dc838af451bbdd469c0d753cb0700e5aa188e))
* **retrieval:** add deterministic entity linker and OpenSearch entity tagging ([ef742d3](https://github.com/rlei-odes/lancy/commit/ef742d3dd6cd0c15b2f3cbf3bc54d70c575f893b))


### Bug Fixes

* **backend,frontend:** raise summary token budget, harden OpenSearch bulk timeouts and add Queue tabs with retry-failed ([fbf4648](https://github.com/rlei-odes/lancy/commit/fbf46489425e2ae6d10ec7b8c9257cccfaa8f078))
* **backend:** originals of several corpora in the citation viewer ([c485278](https://github.com/rlei-odes/lancy/commit/c48527830f5c7fb76b97e9b132587399a889844a))

## [0.12.0](https://github.com/rlei-odes/lancy/compare/v0.11.0...v0.12.0) (2026-12-26)


### Features

* **ingest:** delete documents by filter, re-index shows what it works from ([8a5c918](https://github.com/rlei-odes/lancy/commit/8a5c9186d2cbd06b8a8d46b53213eb0bbdbc28ae)), closes [#14](https://github.com/rlei-odes/lancy/issues/14)
* **ingest:** time limit per job, page progress, stop and start of the ingest ([2749eb7](https://github.com/rlei-odes/lancy/commit/2749eb7954134e4fadc58bc07822b411891d6cb7)), closes [#16](https://github.com/rlei-odes/lancy/issues/16)
* **retrieval:** agent progress, "Answer now" and a time budget in the chat ([9ce9c63](https://github.com/rlei-odes/lancy/commit/9ce9c63eea5d86935c615fa58bc24f713634c85d)), closes [#17](https://github.com/rlei-odes/lancy/issues/17)
* **retrieval:** default period per KB for new chats and searches ([398cf90](https://github.com/rlei-odes/lancy/commit/398cf9082ec4595ae5b42245ca3e72d125fa698a)), closes [#12](https://github.com/rlei-odes/lancy/issues/12)


### Bug Fixes

* **backend:** a push without source_ref keeps its file in a KB with a document source ([02f0535](https://github.com/rlei-odes/lancy/commit/02f0535dab9df9ebb3cf46fdc356037258b2632c))
* **backend:** transformers 5.27.1, no kernels from the Hugging Face Hub ([32d2198](https://github.com/rlei-odes/lancy/commit/32d2198800929a59035f6277f282f3437ab4f947))
* **backend:** unused import and a polling loop in a test, for ruff ([18d6717](https://github.com/rlei-odes/lancy/commit/18d6717c67e0f43628e66409178ea51d4af3a464))
* **frontend:** an ended session leads to the login page ([dd5b929](https://github.com/rlei-odes/lancy/commit/dd5b929ac2f6a0a18850c0a14453764fc3096ffa)), closes [#11](https://github.com/rlei-odes/lancy/issues/11)
* **frontend:** queue page in the administration, with the intake queue's worker, jobs and last day ([43e0cfc](https://github.com/rlei-odes/lancy/commit/43e0cfcb03da2f7b36fd2d953770defb9b10212a))
* **frontend:** rare detected languages grouped as "Others" in the filter ([628acaa](https://github.com/rlei-odes/lancy/commit/628acaa2600ff8bc0e763e9b26c3eafc83cecc61)), closes [#15](https://github.com/rlei-odes/lancy/issues/15)

## [0.11.0](https://github.com/rlei-odes/lancy/compare/v0.10.0...v0.11.0) (2026-12-19)


### Features

* **backend:** originals fetched from the DMS per KB, cached by content ([47ab6dd](https://github.com/rlei-odes/lancy/commit/47ab6dd22a5a770c937b98ea6c15e20e55ced55c))


### Bug Fixes

* **backend:** failed directory logins log their cause ([748e45c](https://github.com/rlei-odes/lancy/commit/748e45c50c063524c40190dbc4bba671903f9f76))
* **backend:** file test follows the parser's content hash argument ([a2f14ca](https://github.com/rlei-odes/lancy/commit/a2f14ca4da738121f4589121d30dd824c6a6adbf))
* **backend:** the LLM set and checked in the administration, in force without a restart ([76f12f9](https://github.com/rlei-odes/lancy/commit/76f12f928fdbafd963a060d84d81c611b8df9fb9))
* **backend:** the saved LLM settings are read at the API's start only ([732e0c4](https://github.com/rlei-odes/lancy/commit/732e0c4c8aaeb0c3168cadce605492f42865bde7))
* **frontend:** upload picker styled as a button, account groups collapsed ([5f9f9f7](https://github.com/rlei-odes/lancy/commit/5f9f9f7bf91e12537c2c5f129ea86bdd5f752220))

## [0.10.0](https://github.com/rlei-odes/lancy/compare/v0.9.0...v0.10.0) (2026-12-19)


### Features

* **backend:** ask about chosen documents, read in full when they fit ([6fc8def](https://github.com/rlei-odes/lancy/commit/6fc8defc082cf9c966a81e29eb406586c04dac92))
* **backend:** open follow-ups, written freely from the previous answer ([5349a58](https://github.com/rlei-odes/lancy/commit/5349a5808181f5d3ef8b378e505445a9d4b2ff46))
* **backend:** the chat shows the model reading, thinking and writing ([f0ca418](https://github.com/rlei-odes/lancy/commit/f0ca4181c3446d0cef13f1953efe2db51f752ffb))
* **backend:** thinking level as a setting, cut-off replies kept for their record ([b51110b](https://github.com/rlei-odes/lancy/commit/b51110b74be7a62f1904a2c34a418801f31a991b))
* **frontend:** buttons respond to hover and click, and show when busy ([b9652df](https://github.com/rlei-odes/lancy/commit/b9652df11b61080ef733e4805d2f8e9262bb8dfc))
* **frontend:** document search as a second kind of inquiry ([96eb03b](https://github.com/rlei-odes/lancy/commit/96eb03b54e0417f1ecc4ccec999740daa17fa022))
* **frontend:** document search as a second kind of inquiry ([0d420d0](https://github.com/rlei-odes/lancy/commit/0d420d00c8ea19be168220898b7cbc24f36ea1a7))
* **frontend:** options follow the chat, and a new inquiry remembers them ([9037222](https://github.com/rlei-odes/lancy/commit/90372224682fcfd52d374e2ebe79ee80c6d4d3e5))
* **frontend:** saved searches in the history, opened without searching ([fecb203](https://github.com/rlei-odes/lancy/commit/fecb20332ffe1c87ea75e06acebe67aa76995095))
* **frontend:** switching from search back to ask animates in reverse ([535f3a6](https://github.com/rlei-odes/lancy/commit/535f3a6ba4b821be54003f0d9ab06b71d050e24c))
* **frontend:** the answer's options in one menu, with the thinking level ([98a9080](https://github.com/rlei-odes/lancy/commit/98a90809d067319f80ce60e1241c81e9f5d20f86))
* **retrieval:** probe shows how each passage was found and scored ([6a05ff2](https://github.com/rlei-odes/lancy/commit/6a05ff242e7aadabaf6faf2d4047be1a692575ea))


### Bug Fixes

* **backend:** a failed answer names the service it could not reach ([e883959](https://github.com/rlei-odes/lancy/commit/e883959225c6588e41fea61b0d7e75a2a2a72c31))
* **backend:** cap a claim's text, quotes and the missing note at 2000 characters ([712e97b](https://github.com/rlei-odes/lancy/commit/712e97b1f0247e8328c6846afd66a523157b6bfd))
* **backend:** close conversation concurrency windows on open streams and JSON turns ([a6d6b32](https://github.com/rlei-odes/lancy/commit/a6d6b3226e28d70f93245b0c6365e4e4381a4962))
* **backend:** defer malformed streamed claims to InvalidReply, dedup parallel agent searches, clamp scope budget ([fdc6ba0](https://github.com/rlei-odes/lancy/commit/fdc6ba065c10f292b1919893d2bc223c5581c017))
* **backend:** preserve open follow-up markdown when stopped and keep record metadata ([8259d2b](https://github.com/rlei-odes/lancy/commit/8259d2bef45bea2b127ceb163660fdf9a1ff3b89))
* **backend:** save searches atomically and keep search_again working after filter changes ([f5a83e6](https://github.com/rlei-odes/lancy/commit/f5a83e6453f4ee92c64635bc56d97de70348854d))
* **backend:** searches asked for in one turn keep to the agent's budget ([fe7157c](https://github.com/rlei-odes/lancy/commit/fe7157c71ca3f2f64980727af94c81171988940a))
* **backend:** the agent's turns think at the chosen level; low by default ([e89c29c](https://github.com/rlei-odes/lancy/commit/e89c29c357180d2c8bdd30c9724f8dd7326dcf70))
* **eval:** a connection per request in run_answers.py ([076a8ad](https://github.com/rlei-odes/lancy/commit/076a8ad2497a4849d9ea0833faadcbaef895f0ba))
* **frontend:** clear checked search documents in one update and guard useDocSearch races ([0eac88d](https://github.com/rlei-odes/lancy/commit/0eac88dce41dfead04cd056d46e6b45c9fdb1258))
* **frontend:** handle empty passages and open-answer citations in the viewer ([d5d3177](https://github.com/rlei-odes/lancy/commit/d5d31773ec9a6b632be13d840b5f2b407676467b))
* **frontend:** the cursor is in the question box when an ask view opens ([5e92540](https://github.com/rlei-odes/lancy/commit/5e925404dcd3d9302e307c7fa348517c67abce06))
* **frontend:** the inquiry choice stays put when switching modes ([aaf0a4b](https://github.com/rlei-odes/lancy/commit/aaf0a4bf541fa4e32f59b2ca91cdbd60f8327217))
* **frontend:** the open toggle's hint is short, the question box unchanged ([f0fdb3f](https://github.com/rlei-odes/lancy/commit/f0fdb3fbd6c85415938c20172bfb6c56a6280465))
* **frontend:** wait for session before loading a conversation so thinking level is kept ([66c91fd](https://github.com/rlei-odes/lancy/commit/66c91fdc13ff8a8d3b295a021f4202972e5e4c62))

## [0.9.0](https://github.com/rlei-odes/lancy/compare/v0.8.1...v0.9.0) (2026-12-13)


### Features

* **deploy:** release images on GHCR for amd64 and arm64 ([f5c8e88](https://github.com/rlei-odes/lancy/commit/f5c8e8847bc55995a8a93ee18ba480a81e0c5643))
* **eval:** golden set of follow-up chains, asked as conversation turns ([fa12231](https://github.com/rlei-odes/lancy/commit/fa12231bed4e617bc138bea853e8dce38b1ef7f5))


### Bug Fixes

* **backend:** batch answers in the language of the questions ([a1f8bfd](https://github.com/rlei-odes/lancy/commit/a1f8bfd966821a5bf6ca4663305ddcc3f057f370))
* **backend:** strip quotes the LLM repeats in a claim's text ([ff81e38](https://github.com/rlei-odes/lancy/commit/ff81e38c3e10a6a1399ca3cc43a8200d28bbb204))
* **config:** room for longer reasoning, ANSWER_MAX_TOKENS 24576 and LLM_TIMEOUT_S 600 ([63054c6](https://github.com/rlei-odes/lancy/commit/63054c637f05e3f250bb707adf089f22fad37627))
* **frontend:** one group and one filter in the KB list ([54a7d9c](https://github.com/rlei-odes/lancy/commit/54a7d9ced17a2f221019e49c1584069415531d9c))
* **frontend:** regenerate api-schema.d.ts from openapi.json ([9e05e61](https://github.com/rlei-odes/lancy/commit/9e05e61a213245df1abaa772b9cad94e6ff1b325))
* **frontend:** regenerate openapi.json for the admin stats description ([1a94bc8](https://github.com/rlei-odes/lancy/commit/1a94bc8785fe83f84b905b06c3c6057d29a902cb))
* **frontend:** the cited passage a link jumps to stands out in wine red, stays collapsed ([e49d40e](https://github.com/rlei-odes/lancy/commit/e49d40eba8a49a1ce51d39bcfc7f197e2b9622be))
* **frontend:** the release in the user menu, the server's version and uptime in the statistics ([c2b7471](https://github.com/rlei-odes/lancy/commit/c2b747173ab02714ed1e2e10633f81302a788d02))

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

# Lancy features

The features of Lancy as one user or another benefits from them, each with its screenshot: the
source for the website and for presentations. A feature is something a user, a quality engineer,
an admin or an integrator gains from; plumbing that serves the app itself is not listed. What each
feature is built on, and how it compares with Lancy 0.x, is in
[docs/feature-inventory.md](../../docs/feature-inventory.md).

The screenshots are taken by `shots.mjs` (README.md) from the demo instance: Anna Muster (quality
engineer, group `qm`) asks in English, the website's language; Carla Admin administers; Ben
Beispiel (group `hr`, the safety data sheets only) asks in German for the German interface. The knowledge bases are the synthetic corpora
of the eval, and of the synthetic ERP data for the object timeline: *Machine documentation* (the DMS corpus, 72 documents of the fictional Kandria
Foodtec AG: manuals, 8D reports, SOPs, change notices, service reports, in four languages),
*Safety data sheets* (20 sheets) and *Parts and projects* (30 documents on six parts of four
customers, with their orders, deliveries, returns and invoices). Website shots are pairs, light and dark, of the whole window
(`out/website/<name>-light.png`, `-dark.png`); feature shots are cropped to the part that shows
the feature, light, at twice the pixel density (`out/features/<name>.png`).

## 1. Answers you can check

| Feature | Who benefits | What it gives them | Screenshot | Shows |
|---|---|---|---|---|
| Chat over a knowledge base | Everyone | A question in any of four languages, an answer written from the company's documents, streamed as it is written. | `chat` (website) | Anna's conversation on the torn belt at Fleischwaren Grossmann at its third turn, a citation opened: her other conversations in the sidebar, the cited passage framed in the documents on the right. |
| Claims with citations | Everyone, auditors | Each claim of the answer cites the passage it comes from, with a verbatim quote that is checked against it. | `claims` | The tightening torque for an M10 A4-80 screw per the works standard KN-100: its claims, each with its citation chips. |
| Documents behind the answer | Everyone | The passages the model was shown, by document; the cited ones marked, their quotes highlighted; a citation jumps to its passage. | `citation-focus` | The documents panel, a cited passage focused (wine-red frame) with its quote highlighted. |
| Citation viewer | Everyone, auditors | The cited PDF opens at the passage, the quoted words marked on the page; other formats show as parsed. | `viewer` | The 8D report on the belt failure, the quote marked on its page. |
| Insufficient evidence | Everyone | When the documents do not answer, Lancy says so instead of guessing; a partial answer names the part left open. | `insufficient` | "What is the warranty period for the KS 350?" answered as insufficient evidence. |
| Follow-up questions | Everyone | A conversation: a follow-up refers back ("that", "there") and is answered from what came before. | `follow-ups` | The Grossmann chain: "Which instrument did the technician use there?", "there" being the customer named two turns earlier. |
| Agent mode | Quality engineers | The model searches again for what the first passages do not cover, and shows each search. A follow-up always goes through it. | `agent` | The follow-up "Which instrument measures the density of these seals at goods-in?" with the searches it added and the parts of the question each answers. |
| Superseded revisions | Quality engineers | Answers come from current revisions; asked for, superseded ones are included and marked. | `superseded` | "How often must the blade edge of the KS 350 be inspected?" with superseded revisions included and marked. |
| Metadata filters | Everyone | A question restricted by document type, release date, language or the DMS's own fields. | `filters` | The filter menu of a new chat, document types offered. |
| Several knowledge bases | Everyone | Each user sees the knowledge bases their directory groups may read, and picks one per conversation. | `kb-picker` | The picker with *Machine documentation* and *Safety data sheets*. |
| Conversation history | Everyone | Conversations by period, searchable, renamed or deleted; each at its own address. | `history` | The sidebar with Anna's conversations. |

## 2. Document search

| Feature | Who benefits | What it gives them | Screenshot | Shows |
|---|---|---|---|---|
| Document search | Everyone | A new inquiry is a question or a search. The search lists the documents that match, best first, with their type, DMS ID, release date and best passage, the search words marked; a click shows the passages found in a document, and the viewer opens it at them. Documents whose name or DMS ID the search names come first. | `search` (website) | The documents found for the belt tension, the change notice ECN-2026-016 selected and its passages beside the results. |
| Ask about chosen documents | Quality engineers | Up to ten documents checked in the search, or one from an answer's documents, become a chat answered from them alone: read in full when they fit, else searched, and the answer says which. | `search-choose`, `ask-documents` | Two documents checked and the bar that asks about them; the composer of the new inquiry about them, its scope and the note that they will be read in full. |

## 3. Objects from the ERP

| Feature | Who benefits | What it gives them | Screenshot | Shows |
|---|---|---|---|---|
| Object timeline | Quality engineers, sales | Everything about a part or a customer on one page: a brief of where it stands, its ERP events beside the documents written about it, month by month; choosing an event marks the others of its order. | `timeline` (website), `timeline-lanes` | The valve housing M47119, its return of 2025 chosen; the year 2025 in full. |
| Years at a glance | Quality engineers, sales | Per year what was delivered less what came back, the orders and documents; the sales where the admin shows them. A year opens to its events. | `timeline-years` | The years 2023 to 2026 of M47119. |
| Objects in the search | Everyone | A search also finds the parts and customers it names, or its documents are about; a click opens their timeline. | `search-objects` (website) | The search "SO-2025-88412 leakage": the order number leads to the part and its customer, above the documents. |
| Ask about an object | Everyone | `@` and a number, name or customer's part number ties a question to that object: answered from its documents, master data and ERP events. | `mention` | The composer offering the parts that start with M47. |

## 4. Explorer: search made visible

| Feature | Who benefits | What it gives them | Screenshot | Shows |
|---|---|---|---|---|
| Retrieval probe | Admins, quality engineers | What the search finds for a query, ranked as an answer would get it: which search found each passage (keyword, vector) and with what score, how far reranking moved it, the keyword hits marked, the reranker's whole pool below the cut; each step's time; no answer written. | `probe` | A probe for the belt tension, the ranked passages with their badges. |
| Chunk browser | Admins | A document's chunks as indexed: sizes, headings, text. | `chunks` | The chunks of one 8D report. |
| Knowledge base statistics | Admins | Chunk sizes, chunks per document, the chunks too long or too short. | `kb-stats` | The statistics of *Machine documentation*. |

## 5. Batch analysis

| Feature | Who benefits | What it gives them | Screenshot | Shows |
|---|---|---|---|---|
| Questions over many documents | Quality engineers | The same questions put to many documents, each read in full; typed answers (text, yes/no, choice, number), each with its quote. | `batch` (website) | "8D reports 2026": five reports, customer, machine, root cause and whether it is confirmed. |
| Question sets | Quality engineers | Questions saved under a name and used again. | `question-sets` | A new analysis with the saved set "8D review". |
| Direct mode | Quality engineers | One instruction applied to each document, such as a summary; the results downloaded as Markdown. | `batch-direct` | Three SOPs summarised for the weekly quality meeting. |

## 6. Administration

| Feature | Who benefits | What it gives them | Screenshot | Shows |
|---|---|---|---|---|
| Knowledge bases and access | Admins | Knowledge bases granted to directory groups; nobody else sees them. | `admin-kbs` | The two knowledge bases with their groups. |
| Filters per knowledge base | Admins | The metadata fields a knowledge base offers as filters, and those a push must carry. | `admin-filters` | The filters of *Machine documentation*. |
| Objects and ERP data | Admins | The types of objects with their number patterns, the state of their briefs; whether sales figures are shown. | `admin-entities` | The *Entities* page with the types project and customer. |
| Documents | Admins | Every pushed version with its state, quality warnings and errors; upload by hand, set invalid, delete. | `admin-documents` | The documents of *Machine documentation*, revisions and states. |
| API tokens | Admins, integrators | Tokens limited to knowledge bases and endpoints, for the DMS and scripts. | `admin-tokens` | The token of the DMS connector with its scopes. |
| Statistics | Admins | Answers per day, speed, logins, ingestion, the database and index; the server's version and uptime. | `admin-stats` (website) | The statistics after Anna's questions. |
| Retrieval settings | Admins | How many candidates the reranker scores, how many passages an answer is written from, how many searches the agent may add. | `admin-general` | The *General* page. |
| Event log | Admins | Every login attempt and what became of every pushed document. | `admin-log` | The log after the push of both corpora. |
| Data retention | Admins | How long chats, answer records and log entries are kept. | `admin-retention` | The retention page. |
| Login | Admins | The company directory over LDAP or OpenID Connect, checked before it is saved. | `admin-login` | The LDAP settings of the demo directory. |

## 7. For everyone

| Feature | Who benefits | What it gives them | Screenshot | Shows |
|---|---|---|---|---|
| German interface | Everyone | The whole interface in German (Swiss spelling), switched in the user menu. | `german` | Ben Beispiel's German question on the safety data sheets, in the German interface. |
| Dark mode | Everyone | Light, dark or the system's choice. | the website pairs | |

## Gaps against lancy.tech

The website shows Lancy 0.x. What it promises and Lancy has differently, or not:

- **API explorer:** the site shows FastAPI's Swagger UI. Lancy serves it at the API's `/docs`, but
  Caddy publishes only `/api/*`, so an installation does not expose it; the API is described in
  [docs/intake-api.md](../../docs/intake-api.md) and [docs/development.md](../../docs/development.md).
- **Embedding model per knowledge base:** dropped by design. One embedder, measured on the golden
  sets; a change means a re-embed of everything.
- **Query expansion and per-KB presets:** replaced by the agent mode, the per-KB reranker
  instruction and filters, and the deployment-wide retrieval settings.
- **Ingestion from the UI:** Lancy 0.x uploaded documents into a KB; Lancy takes them from the DMS
  through the intake API (and an upload by hand per document in the administration).

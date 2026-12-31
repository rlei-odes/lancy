/** The backend's API, through this server's /api proxy (next.config.mjs).
 *  The session is the HttpOnly cookie the login sets; the browser never
 *  holds the token itself. Types: from the backend's OpenAPI schema
 *  (api-schema.d.ts, generated: `npm run api-types`) where its routes
 *  declare a model; written here for the routes that return plain dicts. */
import type { components, operations } from "@/lib/api-schema";
import { readEvents } from "@/lib/sse";

type Schemas = components["schemas"];

/** `default_filters`: what a new inquiry's filter starts with, set by an admin. */
export type Kb = Omit<Schemas["KbOut"], "default_filters"> & { default_filters?: Filters };
export type Me = Omit<Schemas["Me"], "kbs"> & { kbs: Kb[] };

export type Citation = Schemas["CitationOut"];
/** How a claim is set: continuing the paragraph, starting one, a bulleted item, a numbered step. */
export type Layout = Schemas["ClaimOut"]["layout"];
export type Claim = Schemas["ClaimOut"];

export type Source = {
    handle: string;
    id: string;
    doc: string;
    attachment: string | null;
    page_start: number | null;
    page_end: number | null;
    headings: string[];
    score: number;
    text: string;
    doc_id: string | null;
    revision: string | null;
    version: string | null;
    superseded: boolean;
    invalid: boolean;
    /** The document in the DMS, when the push named one. */
    external_url?: string | null;
    /** Other documents with the same passage (the same file under other document IDs): shown once, these named. */
    also_in?: { doc: string; doc_title?: string | null; doc_id?: string | null; revision?: string | null; version?: string | null }[];
};

/** One search of the answer; in a follow-up, first the previous turn's passages ("conversation", no query). */
export type Step = Schemas["StepOut"];

export type AgentRun = {
    exit_reason: string | null;
    llm_steps: number;
    tool_calls: Record<string, number>;
    token_usage: Record<string, number>;
    parts: { part: string; source: string | null }[];
};

export type Answer = {
    answer_id: string;
    question: string;
    /** "failed": a turn that did not complete, `error` names why; "stopped": stopped by the user, the claims written until then kept. */
    status: "answered" | "partial" | "insufficient_evidence" | "failed" | "stopped";
    language: string;
    claims: Claim[];
    missing: string;
    sources: Source[];
    steps: Step[];
    /** In a document scope: its documents read whole ("full") or searched ("passages"). */
    reading?: "full" | "passages" | null;
    /** The thinking level chosen for the answer; null: the deployment's. */
    thinking?: string | null;
    /** Superseded and invalid versions were searched too. */
    include_superseded?: boolean;
    /** "open": an open follow-up, written freely as Markdown (`markdown`, citing sources as [S3]), no claims, no quote
     *  check; `removed_handles`: citations to sources it was not given, taken out. */
    form?: "claims" | "open";
    markdown?: string | null;
    removed_handles?: number;
    agent: AgentRun | null;
    model: string;
    prompt_version: string;
    timings_ms: Record<string, number>;
    usage: Record<string, number>;
    created_at: string | null;
    error?: string | null;
};

/** An answer as the chat shows it, with its KB and conversation: what the citation viewer opens. */
export type AnswerView = { kb: string; conversation_id: string | null; answer: Answer };
/** Where a document's chunks sit on its pages (boxes as page fractions, origin top left). */
export type DocumentPositions = {
    doc: string;
    filename: string;
    original: boolean;
    chunks: {
        id: string;
        part: string;
        chunk_index: number | null;
        page_start: number | null;
        page_end: number | null;
        tokens: number | null;
        boxes: { page: number; box: [number, number, number, number] }[];
        /** The Docling items the chunk is made of. */
        refs: string[];
    }[];
};
/** Batch analysis (lancy.analysis, lancy.batch). */
export type QuestionType = "text" | "boolean" | "number" | "choice";
export type BatchQuestion = { question: string; type: QuestionType; choices: string[] };
export type BatchAnswer = { answer: string | number | boolean | null; quote: string; quote_found: boolean };
/** A direct job's answer: the model's reply to the instruction, as Markdown. */
export type DirectAnswer = { answer: string };
export type BatchItemStatus = "pending" | "ok" | "too_long" | "not_found" | "error";
export type BatchItem = {
    position: number;
    doc: string;
    status: BatchItemStatus;
    answers: BatchAnswer[] | DirectAnswer[] | null;
    tokens: number | null;
    parts: number | null;
    ms: number | null;
    error: string | null;
    finished_at: string | null;
};
export type BatchJob = {
    id: string;
    kb: string;
    title: string;
    questions: BatchQuestion[];
    instruction: string | null; // direct mode (questions empty)
    status: "running" | "stopped" | "done";
    created_at: string;
    finished_at: string | null;
    current: string | null;
    current_ms: number | null; // how long the current document has been read, at the time of the response
    counts: Partial<Record<BatchItemStatus, number>>;
    items?: BatchItem[];
};
export type QuestionSet = { name: string; questions: BatchQuestion[]; instruction: string | null; updated_at: string };
/** What a job or a set asks: typed questions, or one instruction (direct mode). */
export type BatchAsk = { questions: BatchQuestion[]; instruction?: string };

/** A KB's chunk statistics (lancy.stats): histograms as [lower bound, count]. */
export type KbStats = Schemas["KbStats"];

/** A document in the chunk browser's search: its chunk count and token sizes. */
export type ChunkDocument = {
    doc: string;
    chunks: number;
    tokens: { min: number; median: number; max: number };
    superseded: boolean;
    invalid: boolean;
};
/** A document as Docling parsed it (lancy.structure), per part: the file, then an email's attachments. */
export type ParsedCell = { text: string; rowspan: number; colspan: number; header: boolean };
/** `refs`: the Docling items shown in the block (several for a paragraph with formatted words). */
export type ParsedBlock = { ref: string; refs: string[]; page: number | null } & (
    | { kind: "heading"; level: number; text: string }
    | { kind: "sheet" | "text" | "picture"; text: string }
    | { kind: "list_item"; marker: string; depth: number; text: string }
    | { kind: "table"; rows: ParsedCell[][] }
);
export type ParsedPart = { attachment: string | null; blocks: ParsedBlock[] };

/** A metadata filter (lancy.filters): per field its values (any of them), or for a date a range and/or years. */
export type DateFilter = { from?: string; to?: string; years?: number[] };
export type Filters = Record<string, string[] | DateFilter>;
/** A filter a KB offers, with what can be chosen, counted in current documents. */
export type Facet = { field: string; kind: "keyword" | "date"; required: boolean } & (
    | { kind: "keyword"; values: { value: string; documents: number }[] }
    | { kind: "date"; years: { year: number; documents: number }[]; min: string | null; max: string | null }
);
/** A field a KB could offer as a filter (admin), with the current documents carrying it. */
export type KbField = { field: string; kind: "keyword" | "date"; documents: number };
export type KbFilter = Schemas["KbFilter"];

export type EntityType = {
    type: string;
    label: string;
    description: string;
    key_pattern: string | null;
    context_words: string[];
    metadata_fields: string[];
};

export type AdminEntityTypeSummary = EntityType & {
    active_count: number;
    inactive_count: number;
    alias_count: number;
    erp_event_count: number;
};

export type AdminEntityItem = {
    id: number;
    type: string;
    type_label: string;
    key: string;
    label: string | null;
    status: string | null;
    active: boolean;
    updated_at: string;
    aliases: string[];
    docs: number;
    erp_events: number;
    brief_updated_at: string | null;
};

export type AdminEntitiesOverview = {
    types: AdminEntityTypeSummary[];
    kb_summary: {
        kb: string;
        linked_documents: number;
        entities_linked: number;
        briefs_ready: number;
        doc_events: number;
    } | null;
    total: number;
    items: AdminEntityItem[];
};

export type EntityRef = {
    type: string;
    key: string;
    label?: string | null;
    type_label?: string | null;
};

export type EntitySuggestion = {
    type: string;
    type_label: string;
    key: string;
    label: string | null;
    status: string | null;
    aliases: string[];
    matched_alias: string | null;
    documents: number;
    events: number;
};

export type EntityTimelineDocument = {
    doc: string;
    doc_id: string | null;
    title: string | null;
    filename: string;
    document_type: string | null;
    revision: string | null;
    version: string | null;
    dms_status: string | null;
    current: boolean;
    external_url: string | null;
    role: "subject" | "mention";
    source: string;
    confidence: number;
    match_count: number;
    match_share: number | null;
    doc_date: string | null;
    updated_at: string;
};

export type EntityTimelineEvent = {
    id: number;
    origin: "erp" | "document";
    external_id: string | null;
    kb: string | null;
    doc: string | null;
    chunk_id: string | null;
    event_date: string | null;
    date_source: string | null;
    category: string | null;
    summary: string;
    quantity: number | null;
    unit: string | null;
    value: number | null;
    currency: string | null;
    status: string | null;
    attributes: Record<string, unknown>;
    entities: { type: string; key: string; label: string | null }[];
    references: { ref: string; ref_type: string | null; match_mode: string }[];
};

/** One year of a timeline, counted over everything (lancy.entities.years). */
export type EntityYear = {
    year: number;
    erp_events: number;
    documents: number;
    doc_events: number;
    orders: number;
    /** Delivered less returned. */
    quantities: { unit: string | null; delivered: number; returned: number; net: number }[];
    /** Invoiced less credited; empty while an admin leaves sales figures out. */
    sales: { currency: string; invoiced: number; credited: number; net: number }[];
    /** Deliveries and returns without a quantity, missing from `quantities`. */
    without_quantity: number;
};

export type EntityTimeline = {
    kb: string;
    entity: {
        id: number;
        type: string;
        type_label: string;
        key: string;
        match_mode: string;
        label: string | null;
        status: string | null;
        attributes: Record<string, unknown>;
        active: boolean;
        updated_at: string;
        aliases: { alias: string; kind: string | null; match_mode: string; source: string }[];
        relations: {
            direction: "out" | "in";
            rel: string;
            target_type: string;
            target_key: string;
            target_label: string | null;
            attributes: Record<string, unknown>;
            source: string;
        }[];
    };
    brief: { summary: string; citations: string[]; source_watermark: string; model: string; updated_at: string } | null;
    counts: {
        documents_subject: number;
        documents_mention: number;
        erp_events: number;
        doc_events: number;
        per_year: { year: number; count: number }[];
    };
    years: EntityYear[];
    documents: EntityTimelineDocument[];
    events: EntityTimelineEvent[];
};

export type Conversation = {
    id: string;
    kb: string;
    title: string;
    created_at: string;
    updated_at: string;
    turns: number;
    filters: Filters;
    /** The document scope: every turn answered from these documents (`doc`) alone; empty: the whole KB. */
    documents: string[];
    /** Master-data entity scope (ADR 0005). */
    entities?: EntityRef[];
    include_entity_mentions?: boolean;
};
export type ConversationTurns = Conversation & { answers: Answer[] };

/** How users log in (lancy.api DirectorySettings); secrets stay in the environment. */
export type Directory = {
    method: "ldap" | "oidc";
    admin_group: string | null;
    ca_pem: string | null;
    url: string | null;
    bind_template: string;
    base_dn: string;
    user_attribute: string;
    display_name_attribute: string;
    search_bind_dn: string | null;
    timeout_s: number;
    oidc_issuer: string | null;
    oidc_client_id: string;
    oidc_scopes: string;
    oidc_username_claim: string;
    oidc_display_name_claim: string;
    oidc_groups_claim: string;
    oidc_admin_group: string | null;
    oidc_ca_pem: string | null;
    public_url: string | null;
};

export type DirectoryOut = Directory & {
    search_bind_password_set: boolean;
    oidc_client_secret_set: boolean;
    local_login: boolean;
    redirect_uri: string;
};

export type TestStep = { step: string; ok: boolean | null; detail: string; optional?: boolean };

/** Retrieval settings in force, an admin's over the deployment's (lancy.retrieval_settings). */
export type Retrieval = Schemas["Retrieval"];
export type RetrievalSettings = Schemas["RetrievalOut"];

/** The LLM in use, an admin's over the deployment's (lancy.llm_settings); the key stays in the environment. */
export type Llm = Schemas["LLM"];
export type LlmSettings = Schemas["LlmOut"];

/** A KB as admins see it (lancy.kbs.list_kbs). */
export type AdminKb = {
    name: string;
    title: string;
    created_at: string;
    rerank_instruction: string | null;
    groups: string[];
    filters: KbFilter[];
    /** The document source its originals are fetched from (lancy.originals); null: pushed files are kept. */
    document_source: string | null;
};
/** A document source of the deployment (DOCUMENT_SOURCES), never with a credential. */
export type DocumentSource = { name: string; title: string; host: string; auth: string | null; kbs: string[] };
/** The originals cache: files fetched from document sources, and pushed files once indexed. Times are Unix seconds. */
export type OriginalsCache = {
    files: number;
    bytes: number;
    oldest_use: number | null;
    newest_use: number | null;
    max_bytes: number;
    max_days: number;
    kbs: Record<string, { files: number; bytes: number }>;
};
/** An API token without its secret (lancy.tokens). */
export type ApiToken = {
    id: string;
    label: string;
    all_kbs: boolean;
    kbs: string[];
    scopes: string[];
    created_at: string;
    created_by: string | null;
    last_used_at: string | null;
};
export type NewToken = { label: string; all_kbs: boolean; kbs: string[]; scopes: string[] };
export type Account = {
    id: string;
    source: Me["source"];
    username: string;
    display_name: string;
    is_admin: boolean;
    disabled: boolean;
    created_at: string;
    last_login_at: string | null;
    groups: string[];
};
export type NewAccount = { username: string; password: string; display_name: string; groups: string[]; is_admin: boolean };

/** A passage as the retrieval probe returns it (lancy.api Passage). */
export type Passage = Omit<Source, "handle">;
export type Chunk = Passage & { chunk_index: number | null; tokens: number | null };
/** A passage as the probe returns it: how it was found, its scores, its place before reranking. */
export type ProbePassage = Schemas["ProbePassage"];
export type ProbeResult = Schemas["RetrieveResponse"];
/** A document a search found: its metadata, how it was found, its passages best first (none for a name match). */
export type DocumentHit = Schemas["DocumentHit"];
/** The app's search result: the documents, and the master data objects beside them. */
export type DocumentSearch = Schemas["SavedSearchResult"];
export type ObjectHit = Schemas["ObjectHit"];
export type ScopeSize = Schemas["ScopeSize"];
/** A saved document search: its query and options, the documents checked, and (opened) its result as found. */
export type SearchSummary = Schemas["SearchSummary"];
export type SavedSearch = Schemas["SavedSearch"];
/** Documents in one scope, at most (lancy.scope.MAX_DOCUMENTS); more are a batch analysis. */
export const MAX_SCOPE_DOCUMENTS = 10;
export type ChunkPage = { total: number; chunks: Chunk[]; documents: { doc: string; chunks: number }[] };

/** A message of the raw LLM exchange (lancy.debug.messages). */
export type LlmMessage = {
    role: string;
    text: string | null;
    tool_calls?: { tool: string; arguments: unknown }[];
    tool_results?: string[];
};
/** The raw exchange an answer record keeps while LLM debug is on. */
export type LlmIo = { agent: LlmMessage[] | null; answer: LlmMessage[]; reply: string };

type Spread = { median: number; p95: number } | null;
/** Usage statistics (lancy.usage, GET /admin/stats). */
export type UsageStats = {
    days: number;
    answers: {
        total: number;
        users: number;
        per_day: [string, number][];
        per_kb: Record<string, number>;
        status: Record<string, number>;
        agent: number;
        in_conversations: number;
        follow_ups: number;
        prompt_tokens: number;
        completion_tokens: number;
        generate_ms: Spread;
        total_ms: Spread;
        tokens_per_s: Spread;
    };
    logins: Record<string, number>;
    ingest: Record<string, number>;
    database: Record<string, number>;
    index: { bytes: number; kbs: { kb: string; chunks: number; documents: number }[] };
    /** The API's version and when its process started. */
    server: { version: string; started_at: string };
};

/** What the ingest quality checks found in a document (lancy.quality): counts, a few samples per check, the warnings. */
export type QualityChecks = Record<string, number> & { samples: Record<string, string[]>; warnings: QualityWarning[] };
export type QualityWarning =
    | "uncovered"
    | "cells_missing"
    | "single_char_items"
    | "glyphs_in_numbers"
    | "damaged_chars"
    | "empty_chunks"
    | "oversized_chunks"
    | "dense_chunks";

/** A pushed document version (lancy.intake.list_versions). */
export type DocVersion = {
    kb: string;
    doc_id: string;
    revision: string;
    version: string;
    filename: string;
    metadata: Record<string, unknown>;
    status: "pending" | "indexed" | "failed" | "invalid" | "deleted";
    current: boolean;
    chunks: number | null;
    error: string | null;
    pushed_at: string;
    indexed_at: string | null;
    deleted_at: string | null;
    /** The last change of any kind (push, status, current, metadata). */
    updated_at: string | null;
    /** Indexed under another ingest profile than the current one (an earlier parser, chunker or embedder). */
    stale?: boolean;
    /** Other documents' versions with the same file ("doc_id/revision/version"). */
    same_file_as?: string[];
    /** The ingest quality checks (lancy.quality); null for versions indexed before them, or not indexed. */
    checks: QualityChecks | null;
    related: string[];
    doc: string;
};
export type IntakeJob = {
    id: string;
    state: "queued" | "running" | "done" | "failed" | "cancelled";
    step: string | null;
    error: string | null;
    /** A queued job: the jobs before it. */
    queued_ahead?: number;
};

/** An intake job in the queue view, with its version's file name and title. Times are ISO 8601, UTC. */
export type QueueJob = {
    id: string;
    kb: string;
    doc_id: string;
    revision: string;
    version: string;
    state: IntakeJob["state"];
    /** push: a file pushed; reindex: the stored file indexed again. */
    reason: "push" | "reindex";
    step: string | null;
    /** While a PDF is parsed: its pages read, and in all. */
    pages_done: number | null;
    pages_total: number | null;
    error: string | null;
    cancel_requested: boolean;
    created_at: string;
    started_at: string | null;
    finished_at: string | null;
    filename: string | null;
    title: string | null;
};

/** The intake queue (lancy.intake.queue_overview). */
export type Queue = {
    /** The server's time, to compare `worker_contact` with. */
    now: string;
    /** Who stopped the ingest and when; null while it is on. */
    stopped: { by: string; at: string } | null;
    /** Manual out-of-window drain active for document intake. */
    run_now?: boolean;
    /** True while document intake jobs are held until the night window. */
    night_window_holding?: boolean;
    night_window_next_start?: string | null;
    /** The ingest worker's last call to the API since the API started; null: none yet. */
    worker_contact: string | null;
    queued: { total: number; pushes: number; reindexes: number };
    running: QueueJob[];
    /** The queued jobs in the order the worker takes them: pushes, then re-indexes, each oldest first. */
    next: QueueJob[];
    last_day: {
        done: number;
        failed: number;
        cancelled: number;
        done_last_hour: number;
        median_run_seconds: number | null;
        median_wait_seconds: number | null;
    };
    /** Newest first. */
    finished: QueueJob[];
};

export type NightWindowConfig = {
    enabled: boolean;
    start: string;
    end: string;
    timezone: string;
    mode: "all" | "summarize_only";
    include_intake: boolean;
    brief_language: "auto" | "de" | "en" | "fr" | "it";
};

export type NightWindowStatus = NightWindowConfig & {
    active_now: boolean;
    next_start: string | null;
};

export type EntityQueueJob = {
    id: string;
    kind: "link_doc" | "link_entity" | "summarize_doc" | "summarize_entity";
    kb: string | null;
    target: Record<string, unknown>;
    state: "queued" | "running" | "done" | "failed" | "cancelled";
    error: string | null;
    stats: Record<string, unknown>;
    created_at: string;
    started_at: string | null;
    finished_at: string | null;
};

/** The Entity & Timeline Queue (lancy.entity_queue.overview). */
export type EntityQueue = {
    now: string;
    paused: { by: string; at: string } | null;
    run_now: boolean;
    night_window: NightWindowStatus;
    queued: { total: number; linking: number; summarizing: number };
    running: EntityQueueJob[];
    next: EntityQueueJob[];
    last_day: { done: number; failed: number; cancelled: number };
    finished: EntityQueueJob[];
};

/** Versions by what a re-index works from: the cached parse, the file here (parsed again), the file fetched from the
 *  document source first, or nothing (only a new push can index it). */
export type ReindexOrigins = { parsed: number; file: number; fetch: number; missing: number };

/** One entry of the event log (lancy.events). */
export type LogEvent = {
    id: number;
    created_at: string;
    kind: LogKind;
    outcome: string;
    user_id: string | null;
    username: string | null;
    address: string | null;
    kb: string | null;
    subject: string | null;
    detail: {
        chunks?: number;
        filename?: string;
        bytes?: number;
        duration_ms?: number;
        error?: string;
        versions?: number;
        corpus_documents?: number;
        same_file_as?: string[];
    } & Partial<RetentionCounts>;
};
/** What a retention run removes (llm_exchanges: records that lose their raw LLM exchange). */
export type RetentionCounts = {
    conversations: number;
    searches: number;
    answer_records: number;
    llm_exchanges: number;
    events: number;
    batch_jobs: number;
};
/** null: kept for good. */
export type RetentionPolicy = {
    auto: boolean;
    answers_months: number | null;
    llm_io_days: number | null;
    events_months: number | null;
    batch_months: number | null;
};
export type Retention = {
    policy: RetentionPolicy;
    due: RetentionCounts;
    last_run: { at: string; by: string | null; counts: RetentionCounts } | null;
};
export type LogPage = { events: LogEvent[]; total: number; limit: number; offset: number };
/** The event log's filter: the route's query parameters (lancy.events.Kind for the kinds). */
export type LogFilter = NonNullable<operations["admin_events_api_v1_admin_events_get"]["parameters"]["query"]>;
export type LogKind = NonNullable<LogFilter["kind"]>;

export class ApiError extends Error {
    constructor(
        readonly status: number,
        message: string,
        /** Seconds until a refused request may be tried again (429). */
        readonly retryAfter: number | null = null,
    ) {
        super(message);
    }
}

async function apiError(response: Response): Promise<ApiError> {
    let detail = response.statusText;
    try {
        const body = await response.json();
        if (typeof body.detail === "string") detail = body.detail;
        else if (Array.isArray(body.detail)) detail = body.detail.map((d: { msg: string }) => d.msg).join("; ");
    } catch {
        // Not JSON: the status text stands.
    }
    const retry = Number(response.headers.get("Retry-After"));
    return new ApiError(response.status, detail, Number.isFinite(retry) && retry > 0 ? retry : null);
}

/** Set once the page is being left for the login page: a page's requests fail
 *  together, and each further redirect would abort the one before. */
let leaving = false;

/** The error of a failed response. A session that has ended leads to the login
 *  page instead: the page is being left, so the caller gets no error to show.
 *  A 401 of /auth/me (useSession: maybe never logged in) or of the login
 *  itself is the caller's. */
async function failure(path: string, response: Response): Promise<ApiError> {
    if (response.status === 401 && path !== "/auth/me" && path !== "/auth/login") {
        if (!leaving) window.location.replace("/login?error=session");
        leaving = true;
        return new Promise<never>(() => {});
    }
    return apiError(response);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
    const response = await fetch(`/api/v1${path}`, {
        ...init,
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", ...init?.headers },
    });
    if (!response.ok) throw await failure(path, response);
    return response.status === 204 ? (undefined as T) : ((await response.json()) as T);
}

/** A claim as it is generated, before the quote check. */
export type LiveClaim = { layout: Layout; text: string; citations: { source: string; quote: string }[] };

export type AgentTurn = { turn: number; tokens: number; searches: number; max_searches: number };

/** The events of a streamed answer (lancy.api, stream_in_conversation). */
export type AnswerEvent =
    | { event: "search"; data: { query: string; by: Step["by"] } }
    | { event: "step"; data: Step }
    /** The agent's LLM turn under way, with the tokens of all turns so far and the searches it took and may take. */
    | { event: "agent"; data: AgentTurn }
    | { event: "parts"; data: { parts: AgentRun["parts"] } }
    | { event: "sources"; data: { sources: Source[] } }
    | { event: "claim"; data: LiveClaim }
    /** An open follow-up's Markdown as it is written, piece by piece. */
    | { event: "text"; data: { text: string } }
    /** The model's phase once it has the passages: thinking (with its tokens so far) or writing the answer. */
    | { event: "phase"; data: { phase: "thinking" | "writing"; tokens: number } }
    | { event: "answer"; data: Answer }
    | { event: "stopped"; data: Answer }
    | { event: "error"; data: { detail: string } };

/** POSTs `body` and passes each server-sent event to `onEvent` until the
 *  stream ends; resolves with the "answer" (or "stopped") event's data. */
async function streamAnswer(path: string, body: unknown, onEvent: (e: AnswerEvent) => void): Promise<Answer> {
    const response = await fetch(`/api/v1${path}`, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
        body: JSON.stringify(body),
    });
    if (!response.ok) throw await failure(path, response);
    let answer: Answer | null = null;
    for await (const { event, data } of readEvents(response.body!.pipeThrough(new TextDecoderStream()))) {
        const e = { event, data: JSON.parse(data) } as AnswerEvent;
        if (e.event === "error") throw new Error(e.data.detail);
        if (e.event === "answer" || e.event === "stopped") answer = e.data;
        onEvent(e);
    }
    if (!answer) throw new Error("the answer stream ended before the answer");
    return answer;
}

const post = <T>(path: string, body: unknown) => request<T>(path, { method: "POST", body: JSON.stringify(body) });
const conversationPath = (id: string) => `/conversations/${encodeURIComponent(id)}`;
const kbPath = (kb: string) => `/kbs/${encodeURIComponent(kb)}`;
/** A filter as a query parameter: only when it holds anything. */
const filterParam = (filters?: Filters): Record<string, string> =>
    filters && Object.keys(filters).length ? { filters: JSON.stringify(filters) } : {};
const versionPath = (v: { kb: string; doc_id: string; revision: string; version: string }) =>
    `/kbs/${encodeURIComponent(v.kb)}/documents/${encodeURIComponent(v.doc_id)}/revisions/${encodeURIComponent(v.revision)}/versions/${encodeURIComponent(v.version)}`;

export const api = {
    me: () => request<Me>("/auth/me"),
    login: (username: string, password: string) => post<{ user: Me }>("/auth/login", { username, password }),
    logout: () => post<void>("/auth/logout", {}),
    conversations: () => request<Conversation[]>("/conversations"),
    conversation: (id: string) => request<ConversationTurns>(conversationPath(id)),
    /** A new conversation; its KB, filter and optional document/entity scope hold for every turn. */
    createConversation: (
        kb: string,
        filters: Filters,
        documents: string[] = [],
        entities: EntityRef[] = [],
        includeEntityMentions = false,
    ) =>
        post<Conversation>("/conversations", {
            kb,
            filters,
            documents,
            entities,
            include_entity_mentions: includeEntityMentions,
        }),
    entityTypes: () => request<EntityType[]>("/entity-types"),
    saveEntityType: (type: string, body: Omit<EntityType, "type">) =>
        request<EntityType>(`/entity-types/${encodeURIComponent(type)}`, { method: "PUT", body: JSON.stringify(body) }),
    suggestEntities: (kb: string, q: string, type?: string, limit = 12) => {
        const params = new URLSearchParams({ q, limit: String(limit) });
        if (type) params.set("type", type);
        return request<EntitySuggestion[]>(`${kbPath(kb)}/entities/suggest?${params}`);
    },
    /** An object's timeline, its events and documents from one year on, or up to another; `years` covers them all. */
    entityTimeline: (kb: string, type: string, key: string, includeMentions: boolean, years: { from: number; to?: number }) => {
        const q = new URLSearchParams({ include_mentions: String(includeMentions), limit: "500", from_year: String(years.from) });
        if (years.to) q.set("to_year", String(years.to));
        return request<EntityTimeline>(`${kbPath(kb)}/entities/${encodeURIComponent(type)}/${encodeURIComponent(key)}/timeline?${q}`);
    },
    /** A document scope's size before its first question, and whether it will be read in full. */
    scopeSize: (kb: string, documents: string[]) => post<ScopeSize>(`/kbs/${encodeURIComponent(kb)}/scope`, { documents }),
    kbFilters: (kb: string) => request<Facet[]>(`${kbPath(kb)}/filters`),
    adminKbFields: (kb: string) => request<{ documents: number; fields: KbField[] }>(`/admin${kbPath(kb)}/fields`),
    saveKbFilters: (kb: string, filters: KbFilter[]) =>
        request<{ filters: KbFilter[] }>(`/admin${kbPath(kb)}/filters`, { method: "PUT", body: JSON.stringify({ filters }) }),
    /** Pasted lines (DMS numbers, paths, file names) matched to a KB's documents. */
    matchDocuments: (kb: string, lines: string[]) =>
        post<{ found: { line: string; doc: string }[]; missing: string[] }>(`${kbPath(kb)}/documents/match`, { lines }),
    renameConversation: (id: string, title: string) =>
        request<void>(conversationPath(id), { method: "PATCH", body: JSON.stringify({ title }) }),
    deleteConversation: (id: string) => request<void>(conversationPath(id), { method: "DELETE" }),
    /** The next turn of a conversation, streamed; a follow-up always goes through the agent loop. */
    /** `thinking`: a thinking level chosen for the answer; null: the deployment's. `open`: an open follow-up. */
    turn: (
        id: string,
        question: string,
        agent: boolean,
        includeSuperseded: boolean,
        thinking: string | null,
        open: boolean,
        onEvent: (e: AnswerEvent) => void,
    ) =>
        streamAnswer(
            `${conversationPath(id)}/answer/stream`,
            { question, agent, include_superseded: includeSuperseded, ...(thinking ? { thinking } : {}), ...(open ? { open } : {}) },
            onEvent,
        ),
    /** End the agent's search in the answer being written: it is written from the passages found so far. */
    answerNow: (id: string) => post<void>(`${conversationPath(id)}/answer/now`, {}),
    /** Stop the answer being written in a conversation; its stream then ends with the stopped turn. */
    stopAnswer: (id: string) => post<void>(`${conversationPath(id)}/answer/stop`, {}),
    retrievalSettings: () => request<RetrievalSettings>("/admin/retrieval"),
    saveRetrievalSettings: (r: Retrieval) => request<RetrievalSettings>("/admin/retrieval", { method: "PUT", body: JSON.stringify(r) }),
    resetRetrievalSettings: () => request<RetrievalSettings>("/admin/retrieval", { method: "DELETE" }),
    llmSettings: () => request<LlmSettings>("/admin/llm"),
    checkLlm: (l: Llm) => post<TestStep[]>("/admin/llm/check", l),
    saveLlm: (l: Llm) => request<LlmSettings>("/admin/llm", { method: "PUT", body: JSON.stringify(l) }),
    resetLlm: () => request<LlmSettings>("/admin/llm", { method: "DELETE" }),
    adminKbs: () => request<AdminKb[]>("/admin/kbs"),
    adminGroups: () => request<{ groups: string[]; directory: string }>("/admin/groups"),
    adminDefaults: () => request<{ rerank_instruction: string; document_sources: { name: string; title: string }[] }>("/admin/defaults"),
    /** Where a KB's originals come from: a document source, or null to keep its pushed files. */
    saveKbDocumentSource: (name: string, source: string | null) =>
        request<{ document_source: string | null }>(`/admin/kbs/${encodeURIComponent(name)}/document-source`, {
            method: "PUT",
            body: JSON.stringify({ source }),
        }),
    originals: () => request<{ sources: DocumentSource[]; cache: OriginalsCache }>("/admin/originals"),
    clearOriginals: () => request<{ files: number; bytes: number }>("/admin/originals/cache", { method: "DELETE" }),
    saveKb: (name: string, title: string, rerankInstruction: string | null) =>
        request<{ name: string }>(`/admin/kbs/${encodeURIComponent(name)}`, {
            method: "PUT",
            body: JSON.stringify({ title, rerank_instruction: rerankInstruction }),
        }),
    saveKbGroups: (name: string, groups: string[]) =>
        request<{ groups: string[] }>(`/admin/kbs/${encodeURIComponent(name)}/groups`, { method: "PUT", body: JSON.stringify({ groups }) }),
    tokenScopes: () => request<{ scope: string; available: boolean }[]>("/admin/token-scopes"),
    tokens: () => request<ApiToken[]>("/admin/tokens"),
    createToken: (t: NewToken) => post<{ id: string; token: string }>("/admin/tokens", t),
    deleteToken: (id: string) => request<void>(`/admin/tokens/${encodeURIComponent(id)}`, { method: "DELETE" }),
    accounts: () => request<Account[]>("/admin/users"),
    createAccount: (a: NewAccount) => post<{ id: string }>("/admin/users", a),
    saveAccountGroups: (id: string, groups: string[]) =>
        request<{ groups: string[] }>(`/admin/users/${encodeURIComponent(id)}/groups`, { method: "PUT", body: JSON.stringify({ groups }) }),
    setAccountDisabled: (id: string, disabled: boolean) =>
        request<{ disabled: boolean }>(`/admin/users/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ disabled }) }),
    /** A local account's new password; its sessions end. */
    setAccountPassword: (id: string, password: string) =>
        request<{ id: string }>(`/admin/users/${encodeURIComponent(id)}/password`, { method: "PUT", body: JSON.stringify({ password }) }),
    /** Delete a KB with its chunks, intake records, pushed files and batch jobs; answer records stay. */
    deleteKb: (name: string) =>
        request<{ name: string; chunks: number; versions: number; batch_jobs: number }>(`/admin/kbs/${encodeURIComponent(name)}`, {
            method: "DELETE",
        }),
    searchDocuments: (query: string, kb: string, includeSuperseded: boolean, filters: Filters) =>
        post<Schemas["DocumentSearchResponse"]>("/search/documents", { query, kb, include_superseded: includeSuperseded, filters }),
    saveSearch: (query: string, kb: string, includeSuperseded: boolean, filters: Filters) =>
        post<SavedSearch>("/searches", { query, kb, include_superseded: includeSuperseded, filters }),
    searches: () => request<SearchSummary[]>("/searches"),
    search: (id: string) => request<SavedSearch>(`/searches/${encodeURIComponent(id)}`),
    searchAgain: (id: string) => post<SavedSearch>(`/searches/${encodeURIComponent(id)}/run`, {}),
    updateSearch: (id: string, change: { title?: string; checked?: string[] }) =>
        request<SearchSummary>(`/searches/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(change) }),
    deleteSearch: (id: string) => request<void>(`/searches/${encodeURIComponent(id)}`, { method: "DELETE" }),
    /** Passages by chunk ID, in the order given: the viewer opened from a search. */
    passages: (kb: string, ids: string[]) =>
        request<Passage[]>(`/kbs/${encodeURIComponent(kb)}/passages?${new URLSearchParams(ids.map((id) => ["ids", id]))}`),
    /** The probe's view: the whole reranker pool, the first `topK` being what an answer gets. */
    retrieve: (query: string, kb: string, topK: number, rerank: boolean, includeSuperseded: boolean, filters: Filters) =>
        post<ProbeResult>("/retrieve", {
            query,
            kb,
            top_k: topK,
            rerank,
            include_superseded: includeSuperseded,
            filters,
            explain: true,
        }),
    chunkDocuments: (kb: string, name: string, limit = 50, filters?: Filters) =>
        request<{ total: number; documents: ChunkDocument[] }>(
            `${kbPath(kb)}/chunk-documents?${new URLSearchParams({ name, limit: String(limit), ...filterParam(filters) })}`,
        ),
    kbStats: (kb: string) => request<KbStats>(`${kbPath(kb)}/stats`),
    batchJobs: () => request<BatchJob[]>("/batch/jobs"),
    batchJob: (id: string) => request<BatchJob>(`/batch/jobs/${encodeURIComponent(id)}`),
    startBatch: (job: BatchAsk & { kb: string; title: string; docs: string[] }) => post<BatchJob>("/batch/jobs", job),
    stopBatch: (id: string) => post<BatchJob>(`/batch/jobs/${encodeURIComponent(id)}/stop`, {}),
    resumeBatch: (id: string) => post<BatchJob>(`/batch/jobs/${encodeURIComponent(id)}/resume`, {}),
    deleteBatch: (id: string) => request<void>(`/batch/jobs/${encodeURIComponent(id)}`, { method: "DELETE" }),
    batchExportUrl: (id: string, format: "csv" | "json" | "zip") => `/api/v1/batch/jobs/${encodeURIComponent(id)}/export?format=${format}`,
    questionSets: () => request<QuestionSet[]>("/batch/question-sets"),
    saveQuestionSet: (name: string, ask: BatchAsk) =>
        request<{ name: string }>(`/batch/question-sets/${encodeURIComponent(name)}`, { method: "PUT", body: JSON.stringify(ask) }),
    deleteQuestionSet: (name: string) => request<void>(`/batch/question-sets/${encodeURIComponent(name)}`, { method: "DELETE" }),
    chunks: (kb: string, f: { doc?: string; text?: string; offset: number; limit: number }, filters?: Filters) => {
        const q = new URLSearchParams(filterParam(filters));
        for (const [k, v] of Object.entries(f)) if (v !== undefined && v !== "") q.set(k, String(v));
        return request<ChunkPage>(`/kbs/${encodeURIComponent(kb)}/chunks?${q}`);
    },
    answerView: (id: string) => request<AnswerView>(`/answers/${encodeURIComponent(id)}/view`),
    positions: (kb: string, doc: string) =>
        request<DocumentPositions>(`/kbs/${encodeURIComponent(kb)}/positions?${new URLSearchParams({ doc })}`),
    parsed: (kb: string, doc: string) => request<ParsedPart[]>(`/kbs/${encodeURIComponent(kb)}/parsed?${new URLSearchParams({ doc })}`),
    /** The original file, shown inline or, with `download`, saved. */
    fileUrl: (kb: string, doc: string, download = false) =>
        `/api/v1/kbs/${encodeURIComponent(kb)}/file?${new URLSearchParams({ doc, ...(download ? { download: "true" } : {}) })}`,
    answerRecord: (id: string) => request<{ llm_io: LlmIo | null }>(`/answers/${encodeURIComponent(id)}`),
    llmDebug: () => request<{ on: boolean }>("/admin/llm-debug"),
    setLlmDebug: (on: boolean) => request<{ on: boolean }>("/admin/llm-debug", { method: "PUT", body: JSON.stringify({ on }) }),
    stats: (days: number) => request<UsageStats>(`/admin/stats?days=${days}`),
    retention: () => request<Retention>("/admin/retention"),
    retentionDue: (p: RetentionPolicy) => post<RetentionCounts>("/admin/retention/due", p),
    setRetention: (p: RetentionPolicy) => request<Retention>("/admin/retention", { method: "PUT", body: JSON.stringify(p) }),
    applyRetention: () => post<Retention>("/admin/retention/apply", {}),
    documents: (kb: string, filters?: Filters) =>
        request<DocVersion[]>(`${kbPath(kb)}/documents?${new URLSearchParams(filterParam(filters))}`),
    indexed: (kb: string, filters?: Filters) =>
        request<{ doc: string; chunks: number }[]>(`${kbPath(kb)}/indexed?${new URLSearchParams(filterParam(filters))}`),
    /** Push one document version through the intake, as a DMS does; returns its job (null: the same file again). */
    pushDocument: async (
        kb: string,
        docId: string,
        revision: string,
        version: string,
        file: File,
        metadata: Record<string, unknown>,
        deletePrevious: boolean,
    ) => {
        const form = new FormData();
        form.append("file", file);
        form.append("metadata", JSON.stringify(metadata));
        form.append("delete_previous", String(deletePrevious));
        const path = versionPath({ kb, doc_id: docId, revision, version });
        const response = await fetch(`/api/v1${path}`, {
            method: "PUT",
            credentials: "same-origin",
            body: form,
        });
        if (!response.ok) throw await failure(path, response);
        return (await response.json()) as { job_id: string | null; unchanged: boolean };
    },
    job: (id: string) => request<IntakeJob>(`/jobs/${encodeURIComponent(id)}`),
    queue: (finished: "" | "done" | "failed" | "cancelled", limit = 50) =>
        request<Queue>(`/admin/jobs?limit=${limit}${finished ? `&finished=${finished}` : ""}`),
    /** Stop the ingest across all KBs (the running job goes back into the queue), or start it again. */
    setIngestStopped: (stopped: boolean) =>
        request<Pick<Queue, "stopped">>("/admin/ingest", { method: "PUT", body: JSON.stringify({ stopped }) }),
    runIngestNow: () => post<{ run_now: boolean }>("/admin/ingest/run-now", {}),
    cancelJob: (id: string) => post<IntakeJob>(`/jobs/${encodeURIComponent(id)}/cancel`, {}),
    entityQueue: (finished: "" | "done" | "failed" | "cancelled", limit = 30) =>
        request<EntityQueue>(`/admin/entity-queue?limit=${limit}${finished ? `&finished=${finished}` : ""}`),
    setEntityQueuePaused: (paused: boolean) =>
        request<{ paused: { by: string; at: string } | null }>("/admin/entity-queue/paused", {
            method: "PUT",
            body: JSON.stringify({ paused }),
        }),
    runEntityQueueNow: () => post<{ run_now: boolean }>("/admin/entity-queue/run-now", {}),
    retryFailedEntityJobs: () => post<{ requeued: number }>("/admin/entity-queue/retry-failed", {}),
    cancelEntityJob: (id: string) => post<EntityQueueJob>(`/admin/entity-queue/jobs/${encodeURIComponent(id)}/cancel`, {}),
    entitySettings: () => request<Schemas["EntitySettings"]>("/admin/entity-settings"),
    setEntitySettings: (settings: Schemas["EntitySettings"]) =>
        request<Schemas["EntitySettings"]>("/admin/entity-settings", { method: "PUT", body: JSON.stringify(settings) }),
    nightWindow: () => request<NightWindowStatus>("/admin/night-window"),
    setNightWindow: (cfg: NightWindowConfig) =>
        request<NightWindowStatus>("/admin/night-window", { method: "PUT", body: JSON.stringify(cfg) }),
    adminEntitiesOverview: (params: {
        kb?: string;
        type?: string;
        q?: string;
        include_inactive?: boolean;
        limit?: number;
        offset?: number;
    }) => {
        const qs = new URLSearchParams();
        if (params.kb) qs.set("kb", params.kb);
        if (params.type) qs.set("type", params.type);
        if (params.q) qs.set("q", params.q);
        if (params.include_inactive) qs.set("include_inactive", "true");
        if (params.limit !== undefined) qs.set("limit", String(params.limit));
        if (params.offset !== undefined) qs.set("offset", String(params.offset));
        return request<AdminEntitiesOverview>(`/admin/entities/overview${qs.size ? `?${qs}` : ""}`);
    },
    adminSetEntityActive: (type: string, key: string, active: boolean) =>
        request<EntityRef>(`/admin/entities/${encodeURIComponent(type)}/${encodeURIComponent(key)}`, {
            method: "PATCH",
            body: JSON.stringify({ active }),
        }),
    adminPurgeEntity: (type: string, key: string) =>
        request<{
            id: number;
            type: string;
            key: string;
            docs_unlinked: number;
            briefs_deleted: number;
            events_deleted: number;
            chunks_updated: number;
        }>(`/admin/entities/${encodeURIComponent(type)}/${encodeURIComponent(key)}`, { method: "DELETE" }),
    adminPurgeEntityType: (type: string) =>
        request<{
            type: string;
            entities_deleted: number;
            docs_unlinked: number;
            briefs_deleted: number;
            events_deleted: number;
            chunks_updated: number;
        }>(`/admin/entity-types/${encodeURIComponent(type)}`, { method: "DELETE" }),
    adminQueueKbSummaries: (kb: string) =>
        post<{ kb: string; documents_queued: number; entities_queued: number }>(
            `/admin/kbs/${encodeURIComponent(kb)}/entities/summarize`,
            {},
        ),
    setVersionInvalid: (v: DocVersion, invalid: boolean) =>
        request<DocVersion>(versionPath(v), { method: "PATCH", body: JSON.stringify({ invalid }) }),
    /** Index a KB's stale and failed versions again from their stored files; `everything`: all of them. */
    reindex: (kb: string, everything: boolean) => post<{ queued: number }>(`${kbPath(kb)}/reindex`, { everything }),
    /** What a re-index would work from, for the outdated (and failed) versions and for all. */
    reindexPreview: (kb: string) => request<Record<"outdated" | "all", ReindexOrigins>>(`/admin${kbPath(kb)}/reindex`),
    /** Delete chosen documents at once, by `doc`: pushed versions and corpus documents. */
    deleteDocuments: (kb: string, docs: string[]) =>
        post<{ versions: number; corpus_documents: number; chunks: number }>(`/admin${kbPath(kb)}/documents/delete`, { docs }),
    deleteVersion: (v: DocVersion) => request<{ deleted_versions: number }>(versionPath(v), { method: "DELETE" }),
    events: (f: LogFilter) => {
        const q = new URLSearchParams();
        for (const [k, v] of Object.entries(f)) if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
        return request<LogPage>(`/admin/events?${q}`);
    },
    directory: () => request<DirectoryOut>("/admin/directory"),
    saveDirectory: (d: Directory) => request<DirectoryOut>("/admin/directory", { method: "PUT", body: JSON.stringify(d) }),
    checkDirectory: (settings: Directory) => post<TestStep[]>("/admin/directory/check", settings),
    startOidcTest: (settings: Directory) => post<{ url: string }>("/admin/directory/oidc-test", settings),
    oidcTestResult: (state: string) =>
        request<{ done: boolean; steps: TestStep[] }>(`/admin/directory/oidc-test/${encodeURIComponent(state)}`),
    loginMethods: () => request<{ method: "ldap" | "oidc"; local_login: boolean }>("/auth/methods"),
    testDirectory: (settings: Directory, username: string, password: string) =>
        post<TestStep[]>("/admin/directory/test", { settings, username, password }),
};

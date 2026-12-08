/** The backend's API, through this server's /api proxy (next.config.mjs).
 *  The session is the HttpOnly cookie the login sets; the browser never
 *  holds the token itself. Types mirror lancy.api's response models. */

export type Kb = { name: string; title: string };

export type Me = {
    id: string;
    username: string;
    display_name: string;
    source: "ldap" | "local" | "oidc";
    is_admin: boolean;
    groups: string[];
    kbs: Kb[];
};

export type Citation = { source: string; quote: string; quote_found: boolean; superseded: boolean; invalid: boolean };
/** How a claim is set: continuing the paragraph, starting one, a bulleted item, a numbered step. */
export type Layout = "sentence" | "paragraph" | "bullet" | "step";
export type Claim = { text: string; layout: Layout; citations: Citation[] };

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
};

/** One search of the answer; in a follow-up, first the previous turn's passages ("conversation", no query). */
export type Step = { query: string; by: "question" | "agent" | "conversation"; passages: string[]; new: number; ms: number };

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
    status: "answered" | "partial" | "insufficient_evidence";
    language: string;
    claims: Claim[];
    missing: string;
    sources: Source[];
    steps: Step[];
    agent: AgentRun | null;
    model: string;
    prompt_version: string;
    timings_ms: Record<string, number>;
    usage: Record<string, number>;
    created_at: string | null;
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
export type BatchItemStatus = "pending" | "ok" | "too_long" | "not_found" | "error";
export type BatchItem = {
    position: number;
    doc: string;
    status: BatchItemStatus;
    answers: BatchAnswer[] | null;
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
    status: "running" | "stopped" | "done";
    created_at: string;
    finished_at: string | null;
    current: string | null;
    counts: Partial<Record<BatchItemStatus, number>>;
    items?: BatchItem[];
};
export type QuestionSet = { name: string; questions: BatchQuestion[]; updated_at: string };

/** A KB's chunk statistics (lancy.stats): histograms as [lower bound, count]. */
export type KbStats = {
    kb: string;
    chunks: number;
    documents: number;
    tokens: { min: number; max: number; avg: number; percentiles: Record<string, number>; histogram: [number, number][] } | null;
    chunks_per_document: { min: number; median: number; max: number; histogram: [number, number][] } | null;
    flags: { short: number; over_chunk_limit: number; over_rerank_budget: number };
    longest: { doc: string; part: string; chunk_index: number; tokens: number }[];
};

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
export type KbFilter = { field: string; required: boolean };

export type Conversation = { id: string; kb: string; title: string; created_at: string; updated_at: string; turns: number; filters: Filters };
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
export type Retrieval = { rerank_candidates: number; answer_passages: number; agent_searches: number };
export type RetrievalSettings = { current: Retrieval; defaults: Retrieval; saved: boolean };

/** A KB as admins see it (lancy.kbs.list_kbs). */
export type AdminKb = { name: string; title: string; created_at: string; rerank_instruction: string | null; groups: string[]; filters: KbFilter[] };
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
    source: "ldap" | "local" | "oidc";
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
export type ChunkPage = { total: number; chunks: Chunk[]; documents: { doc: string; chunks: number }[] };

/** A message of the raw LLM exchange (lancy.debug.messages). */
export type LlmMessage = { role: string; text: string | null; tool_calls?: { tool: string; arguments: unknown }[]; tool_results?: string[] };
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
};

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
    related: string[];
    doc: string;
};
export type IntakeJob = { id: string; state: "queued" | "running" | "done" | "failed" | "cancelled"; step: string | null; error: string | null };

/** One entry of the event log (lancy.events). */
export type LogEvent = {
    id: number;
    created_at: string;
    kind: "login" | "ingest" | "retention";
    outcome: string;
    user_id: string | null;
    username: string | null;
    address: string | null;
    kb: string | null;
    subject: string | null;
    detail: { chunks?: number; filename?: string; bytes?: number; duration_ms?: number; error?: string; versions?: number } & Partial<RetentionCounts>;
};
/** What a retention run removes (llm_exchanges: records that lose their raw LLM exchange). */
export type RetentionCounts = { conversations: number; answer_records: number; llm_exchanges: number; events: number; batch_jobs: number };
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
export type LogFilter = { kind?: string; outcome?: string; kb?: string; days?: number; limit: number; offset: number };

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

async function request<T>(path: string, init?: RequestInit): Promise<T> {
    const response = await fetch(`/api/v1${path}`, {
        ...init,
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", ...init?.headers },
    });
    if (!response.ok) throw await apiError(response);
    return response.status === 204 ? (undefined as T) : ((await response.json()) as T);
}

/** A claim as it is generated, before the quote check. */
export type LiveClaim = { layout: Layout; text: string; citations: { source: string; quote: string }[] };

/** The events of a streamed answer (lancy.api, stream_in_conversation). */
export type AnswerEvent =
    | { event: "search"; data: { query: string; by: Step["by"] } }
    | { event: "step"; data: Step }
    | { event: "parts"; data: { parts: AgentRun["parts"] } }
    | { event: "sources"; data: { sources: Source[] } }
    | { event: "claim"; data: LiveClaim }
    | { event: "answer"; data: Answer }
    | { event: "error"; data: { detail: string } };

/** POSTs `body` and passes each server-sent event to `onEvent` until the
 *  stream ends; resolves with the "answer" event's data. */
async function streamAnswer(path: string, body: unknown, onEvent: (e: AnswerEvent) => void): Promise<Answer> {
    const response = await fetch(`/api/v1${path}`, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
        body: JSON.stringify(body),
    });
    if (!response.ok) throw await apiError(response);
    const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    let answer: Answer | null = null;
    for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += value.replace(/\r\n?/g, "\n");
        let end;
        while ((end = buffer.indexOf("\n\n")) >= 0) {
            const block = buffer.slice(0, end);
            buffer = buffer.slice(end + 2);
            let event = "";
            const data: string[] = [];
            for (const line of block.split("\n")) {
                if (line.startsWith("event:")) event = line.slice(6).trim();
                else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
            }
            if (!event || !data.length) continue; // a keep-alive comment
            const e = { event, data: JSON.parse(data.join("\n")) } as AnswerEvent;
            if (e.event === "error") throw new Error(e.data.detail);
            if (e.event === "answer") answer = e.data;
            onEvent(e);
        }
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
    /** A new conversation; its KB and filter hold for every turn. */
    createConversation: (kb: string, filters: Filters) => post<Conversation>("/conversations", { kb, filters }),
    kbFilters: (kb: string) => request<Facet[]>(`${kbPath(kb)}/filters`),
    adminKbFields: (kb: string) => request<{ documents: number; fields: KbField[] }>(`/admin${kbPath(kb)}/fields`),
    saveKbFilters: (kb: string, filters: KbFilter[]) =>
        request<{ filters: KbFilter[] }>(`/admin${kbPath(kb)}/filters`, { method: "PUT", body: JSON.stringify({ filters }) }),
    /** Pasted lines (DMS numbers, paths, file names) matched to a KB's documents. */
    matchDocuments: (kb: string, lines: string[]) =>
        post<{ found: { line: string; doc: string }[]; missing: string[] }>(`${kbPath(kb)}/documents/match`, { lines }),
    renameConversation: (id: string, title: string) => request<void>(conversationPath(id), { method: "PATCH", body: JSON.stringify({ title }) }),
    deleteConversation: (id: string) => request<void>(conversationPath(id), { method: "DELETE" }),
    /** The next turn of a conversation, streamed; a follow-up always goes through the agent loop. */
    turn: (id: string, question: string, agent: boolean, includeSuperseded: boolean, onEvent: (e: AnswerEvent) => void) =>
        streamAnswer(`${conversationPath(id)}/answer/stream`, { question, agent, include_superseded: includeSuperseded }, onEvent),
    retrievalSettings: () => request<RetrievalSettings>("/admin/retrieval"),
    saveRetrievalSettings: (r: Retrieval) => request<RetrievalSettings>("/admin/retrieval", { method: "PUT", body: JSON.stringify(r) }),
    resetRetrievalSettings: () => request<RetrievalSettings>("/admin/retrieval", { method: "DELETE" }),
    adminKbs: () => request<AdminKb[]>("/admin/kbs"),
    adminGroups: () => request<{ groups: string[]; directory: string }>("/admin/groups"),
    adminDefaults: () => request<{ rerank_instruction: string }>("/admin/defaults"),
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
    retrieve: (query: string, kb: string, topK: number, rerank: boolean, includeSuperseded: boolean, filters: Filters) =>
        post<{ passages: Passage[]; timings_ms: Record<string, number> }>("/retrieve", {
            query,
            kb,
            top_k: topK,
            rerank,
            include_superseded: includeSuperseded,
            filters,
        }),
    chunkDocuments: (kb: string, name: string, limit = 50, filters?: Filters) =>
        request<{ total: number; documents: ChunkDocument[] }>(
            `${kbPath(kb)}/chunk-documents?${new URLSearchParams({ name, limit: String(limit), ...filterParam(filters) })}`,
        ),
    kbStats: (kb: string) => request<KbStats>(`${kbPath(kb)}/stats`),
    batchJobs: () => request<BatchJob[]>("/batch/jobs"),
    batchJob: (id: string) => request<BatchJob>(`/batch/jobs/${encodeURIComponent(id)}`),
    startBatch: (job: { kb: string; title: string; questions: BatchQuestion[]; docs: string[] }) => post<BatchJob>("/batch/jobs", job),
    stopBatch: (id: string) => post<BatchJob>(`/batch/jobs/${encodeURIComponent(id)}/stop`, {}),
    resumeBatch: (id: string) => post<BatchJob>(`/batch/jobs/${encodeURIComponent(id)}/resume`, {}),
    deleteBatch: (id: string) => request<void>(`/batch/jobs/${encodeURIComponent(id)}`, { method: "DELETE" }),
    batchExportUrl: (id: string, format: "csv" | "json") => `/api/v1/batch/jobs/${encodeURIComponent(id)}/export?format=${format}`,
    questionSets: () => request<QuestionSet[]>("/batch/question-sets"),
    saveQuestionSet: (name: string, questions: BatchQuestion[]) =>
        request<{ name: string }>(`/batch/question-sets/${encodeURIComponent(name)}`, { method: "PUT", body: JSON.stringify({ questions }) }),
    deleteQuestionSet: (name: string) => request<void>(`/batch/question-sets/${encodeURIComponent(name)}`, { method: "DELETE" }),
    chunks: (kb: string, f: { doc?: string; text?: string; offset: number; limit: number }, filters?: Filters) => {
        const q = new URLSearchParams(filterParam(filters));
        for (const [k, v] of Object.entries(f)) if (v !== undefined && v !== "") q.set(k, String(v));
        return request<ChunkPage>(`/kbs/${encodeURIComponent(kb)}/chunks?${q}`);
    },
    answerView: (id: string) => request<AnswerView>(`/answers/${encodeURIComponent(id)}/view`),
    positions: (kb: string, doc: string) => request<DocumentPositions>(`/kbs/${encodeURIComponent(kb)}/positions?${new URLSearchParams({ doc })}`),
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
    documents: (kb: string, filters?: Filters) => request<DocVersion[]>(`${kbPath(kb)}/documents?${new URLSearchParams(filterParam(filters))}`),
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
        const response = await fetch(`/api/v1${versionPath({ kb, doc_id: docId, revision, version })}`, {
            method: "PUT",
            credentials: "same-origin",
            body: form,
        });
        if (!response.ok) throw await apiError(response);
        return (await response.json()) as { job_id: string | null; unchanged: boolean };
    },
    job: (id: string) => request<IntakeJob>(`/jobs/${encodeURIComponent(id)}`),
    setVersionInvalid: (v: DocVersion, invalid: boolean) => request<DocVersion>(versionPath(v), { method: "PATCH", body: JSON.stringify({ invalid }) }),
    deleteVersion: (v: DocVersion) => request<{ deleted_versions: number }>(versionPath(v), { method: "DELETE" }),
    events: (f: LogFilter) => {
        const q = new URLSearchParams();
        for (const [k, v] of Object.entries(f)) if (v !== undefined && v !== "") q.set(k, String(v));
        return request<LogPage>(`/admin/events?${q}`);
    },
    directory: () => request<DirectoryOut>("/admin/directory"),
    saveDirectory: (d: Directory) => request<DirectoryOut>("/admin/directory", { method: "PUT", body: JSON.stringify(d) }),
    checkDirectory: (settings: Directory) => post<TestStep[]>("/admin/directory/check", settings),
    startOidcTest: (settings: Directory) => post<{ url: string }>("/admin/directory/oidc-test", settings),
    oidcTestResult: (state: string) => request<{ done: boolean; steps: TestStep[] }>(`/admin/directory/oidc-test/${encodeURIComponent(state)}`),
    loginMethods: () => request<{ method: "ldap" | "oidc"; local_login: boolean }>("/auth/methods"),
    testDirectory: (settings: Directory, username: string, password: string) => post<TestStep[]>("/admin/directory/test", { settings, username, password }),
};

/** The backend's API, through this server's /api proxy (next.config.mjs).
 *  The session is the HttpOnly cookie the login sets; the browser never
 *  holds the token itself. Types mirror lancy.api's response models. */

export type Kb = { name: string; title: string };

export type Me = {
    id: string;
    username: string;
    display_name: string;
    source: "ldap" | "local";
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

export type Conversation = { id: string; kb: string; title: string; created_at: string; updated_at: string; turns: number };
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

/** A KB as admins see it (lancy.kbs.list_kbs). */
export type AdminKb = { name: string; title: string; created_at: string; rerank_instruction: string | null; groups: string[] };
export type ServiceToken = { id: string; label: string; created_at: string };
export type Account = {
    id: string;
    source: "ldap" | "local";
    username: string;
    display_name: string;
    is_admin: boolean;
    disabled: boolean;
    created_at: string;
    last_login_at: string | null;
    groups: string[];
};
export type NewAccount = { username: string; password: string; display_name: string; groups: string[]; is_admin: boolean };

/** One entry of the event log (lancy.events). */
export type LogEvent = {
    id: number;
    created_at: string;
    kind: "login" | "ingest";
    outcome: string;
    user_id: string | null;
    username: string | null;
    address: string | null;
    kb: string | null;
    subject: string | null;
    detail: { chunks?: number; filename?: string; bytes?: number; duration_ms?: number; error?: string; versions?: number };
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

export const api = {
    me: () => request<Me>("/auth/me"),
    login: (username: string, password: string) => post<{ user: Me }>("/auth/login", { username, password }),
    logout: () => post<void>("/auth/logout", {}),
    conversations: () => request<Conversation[]>("/conversations"),
    conversation: (id: string) => request<ConversationTurns>(conversationPath(id)),
    createConversation: (kb: string) => post<Conversation>("/conversations", { kb }),
    renameConversation: (id: string, title: string) =>
        request<void>(conversationPath(id), { method: "PATCH", body: JSON.stringify({ title }) }),
    deleteConversation: (id: string) => request<void>(conversationPath(id), { method: "DELETE" }),
    /** The next turn of a conversation, streamed; a follow-up always goes through the agent loop. */
    turn: (id: string, question: string, agent: boolean, includeSuperseded: boolean, onEvent: (e: AnswerEvent) => void) =>
        streamAnswer(`${conversationPath(id)}/answer/stream`, { question, agent, include_superseded: includeSuperseded }, onEvent),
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
    tokens: (kb: string) => request<ServiceToken[]>(`/admin/kbs/${encodeURIComponent(kb)}/tokens`),
    createToken: (kb: string, label: string) => post<{ id: string; token: string }>(`/admin/kbs/${encodeURIComponent(kb)}/tokens`, { label }),
    deleteToken: (kb: string, id: string) =>
        request<void>(`/admin/kbs/${encodeURIComponent(kb)}/tokens/${encodeURIComponent(id)}`, { method: "DELETE" }),
    accounts: () => request<Account[]>("/admin/users"),
    createAccount: (a: NewAccount) => post<{ id: string }>("/admin/users", a),
    saveAccountGroups: (id: string, groups: string[]) =>
        request<{ groups: string[] }>(`/admin/users/${encodeURIComponent(id)}/groups`, { method: "PUT", body: JSON.stringify({ groups }) }),
    setAccountDisabled: (id: string, disabled: boolean) =>
        request<{ disabled: boolean }>(`/admin/users/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ disabled }) }),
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
    testDirectory: (settings: Directory, username: string, password: string) =>
        post<TestStep[]>("/admin/directory/test", { settings, username, password }),
};

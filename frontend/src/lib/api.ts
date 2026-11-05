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
export type Claim = { text: string; citations: Citation[] };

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

export type Directory = {
    url: string | null;
    bind_template: string;
    base_dn: string;
    user_attribute: string;
    display_name_attribute: string;
    search_bind_dn: string | null;
    ca_pem: string | null;
    admin_group: string | null;
    timeout_s: number;
};

export type DirectoryOut = Directory & { search_bind_password_set: boolean; local_login: boolean };

export type TestStep = { step: string; ok: boolean | null; detail: string };

export class ApiError extends Error {
    constructor(
        readonly status: number,
        message: string,
    ) {
        super(message);
    }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
    const response = await fetch(`/api/v1${path}`, {
        ...init,
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", ...init?.headers },
    });
    if (!response.ok) {
        let detail = response.statusText;
        try {
            const body = await response.json();
            if (typeof body.detail === "string") detail = body.detail;
            else if (Array.isArray(body.detail)) detail = body.detail.map((d: { msg: string }) => d.msg).join("; ");
        } catch {
            // Not JSON: the status text stands.
        }
        throw new ApiError(response.status, detail);
    }
    return response.status === 204 ? (undefined as T) : ((await response.json()) as T);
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
    /** The next turn of a conversation; a follow-up always goes through the agent loop. */
    turn: (id: string, question: string, agent: boolean, includeSuperseded: boolean) =>
        post<Answer>(`${conversationPath(id)}/answer`, { question, agent, include_superseded: includeSuperseded }),
    directory: () => request<DirectoryOut>("/admin/directory"),
    saveDirectory: (d: Directory) => request<DirectoryOut>("/admin/directory", { method: "PUT", body: JSON.stringify(d) }),
    testDirectory: (settings: Directory, username: string, password: string) =>
        post<TestStep[]>("/admin/directory/test", { settings, username, password }),
};

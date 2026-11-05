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

async function apiError(response: Response): Promise<ApiError> {
    let detail = response.statusText;
    try {
        const body = await response.json();
        if (typeof body.detail === "string") detail = body.detail;
        else if (Array.isArray(body.detail)) detail = body.detail.map((d: { msg: string }) => d.msg).join("; ");
    } catch {
        // Not JSON: the status text stands.
    }
    return new ApiError(response.status, detail);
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
    directory: () => request<DirectoryOut>("/admin/directory"),
    saveDirectory: (d: Directory) => request<DirectoryOut>("/admin/directory", { method: "PUT", body: JSON.stringify(d) }),
    testDirectory: (settings: Directory, username: string, password: string) =>
        post<TestStep[]>("/admin/directory/test", { settings, username, password }),
};

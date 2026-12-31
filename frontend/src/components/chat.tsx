"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { cn } from "@/lib/cn";
import { conversationOptions, keepKb, keepOptions, lastOptions, pickKb } from "@/lib/answer-options";
import { usePathname, useRouter } from "next/navigation";
import { PanelRight, RotateCcw } from "lucide-react";
import { api, Answer, ApiError, Conversation, ScopeSize, SearchSummary } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { AnswerView } from "@/components/answer-view";
import { AppFrame } from "@/components/app-frame";
import { ChatSidebar, HistoryItem } from "@/components/chat-sidebar";
import { Composer, Options } from "@/components/composer";
import { InquiryChoice, SearchBar, searchHref, SearchPanel, SearchResults, useDocSearch } from "@/components/doc-search";
import { DocumentsPanel } from "@/components/documents-panel";
import { startFilters } from "@/lib/default-filters";
import { useFacets } from "@/components/filter-bar";
import { applyEvent, emptyLive, Live, LiveAnswer } from "@/components/live-answer";
import { LoadingState } from "@/components/loading-state";

type Turn = {
    id: number;
    question: string;
    kb: string;
    answer?: Answer;
    live?: Live;
    error?: string;
    // Shown under a turn still being written: a stop that did not reach the server.
    notice?: string;
    seconds?: number;
    startedAt?: number; // performance.now() when asked in this session
};

const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Why an answer failed, in words a user can act on; the server's detail follows in parentheses. */
function answerError(e: unknown, t: ReturnType<typeof useI18n>["t"]): string {
    const detail = errorText(e);
    if (e instanceof ApiError) {
        if (e.status === 404) return t("error.gone", { detail });
        if (e.status >= 500) return t("error.server", { detail });
        return t("error.refused", { detail });
    }
    // fetch rejects with a TypeError when the server cannot be reached at all.
    if (e instanceof TypeError) return t("error.unreachable");
    return t("error.failed", { detail });
}

/** The chat: the user's conversations, the open one (at /c/{id}; / is a new
 *  one, created with its first question) and the documents panel. Mounted
 *  once for both routes, so the first answer does not reload the page. */
export function Chat() {
    const { t } = useI18n();
    const { me, logout } = useSession();
    const pathname = usePathname();
    const router = useRouter();
    const routeId = pathname.match(/^\/c\/([^/]+)/)?.[1] ?? null;
    // The kind of inquiry: a chat (/, /c/{id}) or a document search (/search, a saved one at /search/{id}).
    const mode = pathname === "/search" || pathname.startsWith("/search/") ? "search" : "chat";

    const [conversationId, setConversationId] = useState<string | null>(null);
    const idRef = useRef<string | null>(null);
    // Incremented whenever the view leaves the current chat (opening another or starting a new one).
    const viewRef = useRef(0);
    const [turns, setTurns] = useState<Turn[]>([]);
    const [loading, setLoading] = useState(false);
    const [stopping, setStopping] = useState(false);
    const [loadError, setLoadError] = useState<string | null>(null);
    const [list, setList] = useState<Conversation[]>([]);
    const [searchList, setSearchList] = useState<SearchSummary[]>([]);
    // The next question as an open follow-up (docs/adr/0002-open-follow-ups.md).
    const [openNext, setOpenNext] = useState(false);
    const [listError, setListError] = useState<string | null>(null);
    // Searching further (the agent loop) is on unless turned off; the thinking level is the deployment's unless chosen.
    const [options, setOptions] = useState<Options>({
        kb: "",
        agent: true,
        includeSuperseded: false,
        filters: {},
        documents: [],
        entities: [],
        includeEntityMentions: false,
        thinking: null,
    });
    const [panel, setPanel] = useState<{ turn: number; focus: string | null } | null>(null);
    const [panelOpen, setPanelOpen] = useState(true);
    const scroller = useRef<HTMLDivElement>(null);
    // Whether the view follows new content: while the reader is at the bottom.
    const follow = useRef(true);
    const nextId = useRef(1);
    const { facets, loaded: facetsLoaded } = useFacets(options.kb);

    // The composer leaves when the search opens: it slides out, then is removed (at once with reduced motion). Back to a
    // question, the same in reverse: the search bar lifts out (`barLeaving`) and the composer slides up (`composerEntering`).
    const [composerGone, setComposerGone] = useState(mode === "search");
    const questionBox = useRef<HTMLTextAreaElement>(null);
    // A question is typed where the view opens: the first page, back from a search, a new inquiry, another conversation.
    const signedIn = !!me;
    useEffect(() => {
        if (mode === "chat") questionBox.current?.focus();
    }, [mode, conversationId, signedIn]);
    const [barLeaving, setBarLeaving] = useState(false);
    const [composerEntering, setComposerEntering] = useState(false);
    const [shownMode, setShownMode] = useState(mode);
    if (shownMode !== mode) {
        // Set while rendering the new mode, so neither the bar nor the composer misses a frame.
        setShownMode(mode);
        setBarLeaving(mode === "chat");
        setComposerEntering(mode === "chat" && composerGone);
        if (mode === "chat") setComposerGone(false);
    }
    const busy = loading || turns.some((turn) => !turn.answer && !turn.error);
    // An answer is streaming in a conversation that exists, so it can be stopped.
    const writing = !!conversationId && turns.some((turn) => turn.live && !turn.answer && !turn.error);

    // The history: the user's conversations and saved searches.
    const refreshList = useCallback(
        () =>
            Promise.all([api.conversations(), api.searches()])
                .then(([items, searches]) => {
                    setList(items);
                    setSearchList(searches);
                    setListError(null);
                })
                .catch((e) => setListError(errorText(e))),
        [],
    );

    const changeOptions = useCallback((next: Options) => {
        setOptions((current) => {
            if (next.kb && next.kb !== current.kb) keepKb(next.kb);
            return next;
        });
    }, []);

    const search = useDocSearch(
        mode === "search",
        (o) => {
            if (o.kb) keepKb(o.kb);
            setOptions((current) => ({ ...current, ...o }));
        },
        refreshList,
    );

    const show = useCallback((id: string | null) => {
        viewRef.current += 1;
        idRef.current = id;
        setConversationId(id);
        setTurns([]);
        setOpenNext(false);
        setPanel(null);
        setLoadError(null);
        setLoading(false);
        setStopping(false);
        follow.current = true;
    }, []);

    useEffect(() => {
        if (me) refreshList();
    }, [me, refreshList]);

    // A thinking level kept or recorded is used only while the model offers it (else the default); the default
    // itself is null, as the Options set it.
    const allowed = useCallback(
        (o: Options): Options => ({
            ...o,
            thinking: o.thinking && me?.thinking_levels?.includes(o.thinking) && o.thinking !== me.thinking_default ? o.thinking : null,
        }),
        [me],
    );

    useEffect(() => {
        // The first page: URL preference, else last selected KB, else the first KB, plus the last question's options.
        // Also honours `/?kb=...&entity=type:key` links from the Entity Timeline view.
        if (me && !options.kb && me.kbs.length) {
            const params = new URLSearchParams(window.location.search);
            const paramKb = params.get("kb");
            const kb = pickKb(me.kbs, paramKb);
            if (paramKb && kb === paramKb) keepKb(kb);
            const entityParam = params.get("entity");
            const entityLabel = params.get("entity_label");
            const parsedEntity =
                entityParam && entityParam.includes(":")
                    ? [
                          {
                              type: entityParam.slice(0, entityParam.indexOf(":")),
                              key: entityParam.slice(entityParam.indexOf(":") + 1),
                              label: entityLabel || undefined,
                          },
                      ]
                    : [];
            setOptions((o) =>
                allowed({
                    ...o,
                    kb,
                    filters: parsedEntity.length ? {} : startFilters(me.kbs, kb),
                    entities: parsedEntity,
                    includeEntityMentions: false,
                    ...lastOptions(),
                }),
            );
        }
    }, [me, options.kb, allowed]);

    // The address names the conversation; after the first answer this
    // component sets it itself (`ask`), and nothing is loaded then.
    useEffect(() => {
        if (!me) return;
        if (routeId === idRef.current) return;
        show(routeId);
        if (!routeId) return;
        setLoading(true);
        api.conversation(routeId)
            .then((c) => {
                if (idRef.current !== c.id) return;
                // The options it ran with, so the next question asks as the earlier ones did.
                setOptions((o) =>
                    allowed({
                        ...o,
                        kb: c.kb,
                        filters: c.filters,
                        documents: c.documents ?? [],
                        entities: c.entities ?? [],
                        includeEntityMentions: !!c.include_entity_mentions,
                        ...conversationOptions(c.answers, (c.documents ?? []).length > 0),
                    }),
                );
                const loaded: Turn[] = c.answers.map((answer) =>
                    answer.status === "failed"
                        ? {
                              id: nextId.current++,
                              question: answer.question,
                              kb: c.kb,
                              error: t("error.failed", { detail: answer.error ?? "" }),
                          }
                        : {
                              id: nextId.current++,
                              question: answer.question,
                              kb: c.kb,
                              answer,
                              seconds: answer.timings_ms.total !== undefined ? answer.timings_ms.total / 1000 : undefined,
                          },
                );
                setTurns(loaded);
                const last = [...loaded].reverse().find((turn) => turn.answer);
                if (last) setPanel({ turn: last.id, focus: null });
            })
            .catch((e) => {
                if (idRef.current !== routeId) return;
                setLoadError(
                    e instanceof ApiError && e.status === 404 ? t("chat.notFound") : t("chat.loadError", { detail: errorText(e) }),
                );
            })
            .finally(() => idRef.current === routeId && setLoading(false));
    }, [routeId, me, show, allowed, t]);

    // Instant, not smooth: a smooth scroll's own scroll events would read as the reader leaving the bottom.
    useEffect(() => {
        const el = scroller.current;
        if (el && follow.current) el.scrollTop = el.scrollHeight;
    }, [turns]);

    const onScroll = () => {
        const el = scroller.current;
        if (el) follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    };

    // The scope's estimated size, for the composer: whether it will be read in full.
    const [scopeSize, setScopeSize] = useState<ScopeSize | null>(null);
    const scopeKey = options.documents.length ? `${options.kb}\n${options.documents.join("\n")}` : "";
    useEffect(() => {
        setScopeSize(null);
        if (!scopeKey) return;
        const [kb, ...documents] = scopeKey.split("\n");
        let current = true;
        api.scopeSize(kb, documents)
            .then((size) => current && setScopeSize(size))
            .catch(() => current && setScopeSize(null)); // the estimate is a hint; the turn decides
        return () => {
            current = false;
        };
    }, [scopeKey]);

    if (!me) return null;

    const kbTitle = (name: string) => me.kbs.find((kb) => kb.name === name)?.title ?? name;

    const ask = async (question: string) => {
        const id = nextId.current++;
        const kb = options.kb;
        // An open follow-up is chosen per question: the next one is checked again unless chosen anew.
        const open = openNext && turns.some((turn) => turn.answer && turn.answer.status !== "stopped");
        setOpenNext(false);
        const t0 = performance.now();
        const view = viewRef.current;
        follow.current = true;
        setTurns((prev) => [...prev, { id, question, kb, startedAt: t0 }]);
        let conversation = idRef.current;
        try {
            if (!conversation) {
                conversation = (
                    await api.createConversation(kb, options.filters, options.documents, options.entities, options.includeEntityMentions)
                ).id;
                if (viewRef.current !== view) return; // the user moved to another or a new chat meanwhile
                idRef.current = conversation;
                setConversationId(conversation);
                window.history.replaceState(null, "", `/c/${conversation}`);
            }
            keepKb(kb);
            keepOptions({ agent: options.agent, includeSuperseded: options.includeSuperseded, thinking: options.thinking });
            const answer = await api.turn(conversation, question, options.agent, options.includeSuperseded, options.thinking, open, (e) => {
                if (viewRef.current !== view) return;
                setTurns((prev) => prev.map((turn) => (turn.id === id ? { ...turn, live: applyEvent(turn.live ?? emptyLive, e) } : turn)));
            });
            if (viewRef.current !== view) return; // the user has moved on
            const seconds = (performance.now() - t0) / 1000;
            setTurns((prev) => prev.map((turn) => (turn.id === id ? { ...turn, answer, live: undefined, seconds } : turn)));
            setPanel({ turn: id, focus: null });
        } catch (e) {
            if (viewRef.current !== view) return;
            setTurns((prev) => prev.map((turn) => (turn.id === id ? { ...turn, error: answerError(e, t) } : turn)));
        } finally {
            if (viewRef.current === view) setStopping(false);
        }
        refreshList();
    };

    const stop = () => {
        const id = idRef.current;
        if (!id || stopping) return;
        setStopping(true);
        // The stream then ends with the stopped turn, which `ask` shows like any answer.
        api.stopAnswer(id).catch((e) => {
            if (idRef.current !== id) return;
            setStopping(false);
            setTurns((prev) =>
                prev.map((turn) =>
                    turn.live && !turn.answer && !turn.error ? { ...turn, notice: t("chat.stopError", { detail: errorText(e) }) } : turn,
                ),
            );
        });
    };

    const answerNow = async () => {
        const id = idRef.current;
        if (!id) return;
        try {
            await api.answerNow(id);
        } catch (e) {
            if (idRef.current === id)
                setTurns((prev) =>
                    prev.map((turn) =>
                        turn.live && !turn.answer && !turn.error
                            ? { ...turn, notice: t("live.answerNowError", { detail: errorText(e) }) }
                            : turn,
                    ),
                );
            throw e;
        }
    };

    const newChat = () => {
        show(null);
        setOptions((o) =>
            allowed({
                ...o,
                documents: [],
                entities: [],
                includeEntityMentions: false,
                filters: startFilters(me.kbs, o.kb, o.filters),
                ...lastOptions(),
            }),
        );
        router.push("/");
    };

    // A new inquiry about chosen documents of a KB (a document scope): from the search or an answer's documents.
    const askAbout = (kb: string, documents: string[]) => {
        keepKb(kb);
        show(null);
        setOptions((o) => allowed({ ...o, kb, documents, entities: [], includeEntityMentions: false, filters: {}, ...lastOptions() }));
        router.push("/");
    };

    const rename = (item: HistoryItem, title: string) => {
        (item.kind === "search" ? api.updateSearch(item.id, { title }) : api.renameConversation(item.id, title))
            .then(refreshList)
            .catch((e) => setListError(errorText(e)));
    };

    const remove = (item: HistoryItem) => {
        (item.kind === "search" ? api.deleteSearch(item.id) : api.deleteConversation(item.id))
            .then(() => {
                if (item.id === (item.kind === "search" ? search.id : idRef.current)) newChat();
                return refreshList();
            })
            .catch((e) => setListError(errorText(e)));
    };

    const open = (turn: number, focus: string | null) => {
        setPanel({ turn, focus });
        setPanelOpen(true);
    };

    const panelTurn = turns.find((turn) => turn.id === panel?.turn) ?? [...turns].reverse().find((turn) => turn.answer);
    const title =
        mode === "search"
            ? searchList.find((s) => s.id === search.id)?.title || search.query || t("search.title")
            : list.find((c) => c.id === conversationId)?.title || turns[0]?.question || "";
    const startSearch = (query: string) => {
        keepKb(options.kb);
        return search.run(query, options);
    };

    return (
        <AppFrame
            sidebar={
                <ChatSidebar
                    me={me}
                    conversations={list}
                    searches={searchList}
                    error={listError}
                    current={mode === "search" ? search.id : conversationId}
                    onNew={newChat}
                    onOpen={(item) =>
                        item.kind === "search"
                            ? item.id !== search.id && router.push(`/search/${item.id}`)
                            : item.id !== idRef.current && router.push(`/c/${item.id}`)
                    }
                    onRename={rename}
                    onDelete={remove}
                    onLogout={logout}
                />
            }
        >
            <section className="relative flex h-full min-w-0 flex-1 flex-col">
                {/* A new inquiry's choice, at one place in both modes (below the header and the search bar), so it stays put
                    while the search bar drops in and the composer leaves. */}
                {me.kbs.length > 0 &&
                    (mode === "search"
                        ? !search.opened && !search.busy
                        : !conversationId && turns.length === 0 && !loading && !loadError) && (
                        <div className="pointer-events-none absolute inset-x-0 top-[16.75rem] z-10 px-6">
                            <div className="pointer-events-auto flex flex-col gap-8">
                                <p className="text-center text-2xl font-medium">
                                    {mode === "chat" && options.documents.length > 0
                                        ? options.documents.length === 1
                                            ? t("scope.welcomeOne")
                                            : t("scope.welcome", { count: options.documents.length })
                                        : t(mode === "search" ? "search.welcome" : "chat.welcome")}
                                </p>
                                <InquiryChoice
                                    mode={mode}
                                    hidden={mode === "chat" && options.documents.length > 0}
                                    onAsk={mode === "search" ? newChat : () => {}}
                                    onSearch={mode === "search" ? () => {} : () => router.push(searchHref("", options))}
                                />
                            </div>
                        </div>
                    )}
                <header className="flex h-14 shrink-0 items-center gap-3 border-b border-border px-5">
                    <h1 className="min-w-0 flex-1 truncate font-medium">{title}</h1>
                    <button
                        type="button"
                        onClick={() => setPanelOpen((v) => !v)}
                        aria-pressed={panelOpen}
                        aria-label={t("docs.title")}
                        className="hidden h-9 items-center gap-2 rounded-lg px-2 text-sm text-muted-foreground hover:bg-muted hover:text-foreground lg:flex"
                    >
                        <PanelRight className="h-[18px] w-[18px]" />
                        {t("docs.title")}
                    </button>
                </header>

                {(mode === "search" || barLeaving) && me.kbs.length > 0 && (
                    <SearchBar
                        leaving={mode !== "search"}
                        onLeft={() => setBarLeaving(false)}
                        kbs={me.kbs}
                        facets={facets}
                        facetsLoaded={facetsLoaded}
                        options={options}
                        onOptions={changeOptions}
                        initial={search.query}
                        busy={search.busy}
                        onSearch={startSearch}
                    />
                )}

                {mode === "search" ? (
                    <div className="flex-1 overflow-y-auto px-6 py-6">
                        <div className="mx-auto flex max-w-[860px] flex-col gap-7">
                            {me.kbs.length === 0 && <p className="text-center text-muted-foreground">{t("chat.noKb")}</p>}
                            <SearchResults
                                kb={options.kb}
                                result={search.result}
                                busy={search.busy}
                                error={search.error}
                                selected={search.selected}
                                onSelect={(doc) => {
                                    search.select(doc);
                                    setPanelOpen(true);
                                }}
                                checked={search.checked}
                                onCheck={search.check}
                                onClearChecked={search.clearChecked}
                                onAsk={(documents) => askAbout(options.kb, documents)}
                                searchedAt={search.searchedAt}
                                onAgain={search.again}
                            />
                        </div>
                    </div>
                ) : (
                    <div ref={scroller} onScroll={onScroll} className="flex-1 overflow-y-auto px-6 py-8">
                        <div className="mx-auto flex max-w-[760px] flex-col gap-7">
                            {me.kbs.length === 0 && <p className="text-center text-muted-foreground">{t("chat.noKb")}</p>}
                            {loadError && <p className="pt-24 text-center text-muted-foreground">{loadError}</p>}
                            {loading && <LoadingState text={t("chat.loading")} className="justify-center pt-24" />}
                            {turns.map((turn) => (
                                <div key={turn.id} className="flex flex-col gap-4">
                                    <div className="self-end whitespace-pre-wrap rounded-2xl bg-muted px-4 py-2.5 [overflow-wrap:anywhere] max-w-[80%]">
                                        {turn.question}
                                    </div>
                                    <div className="flex gap-3.5">
                                        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-primary text-sm font-semibold text-primary-foreground">
                                            L
                                        </span>
                                        <div className="min-w-0 flex-1">
                                            {turn.answer ? (
                                                <AnswerView
                                                    answer={turn.answer}
                                                    kbTitle={kbTitle(turn.kb)}
                                                    seconds={turn.seconds}
                                                    active={panelOpen && panelTurn?.id === turn.id}
                                                    admin={me.is_admin}
                                                    onOpen={(handle) => open(turn.id, handle ?? null)}
                                                />
                                            ) : turn.error ? (
                                                <div className="flex items-start gap-3 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">
                                                    <p className="min-w-0 flex-1">{turn.error}</p>
                                                    <button
                                                        type="button"
                                                        onClick={() => ask(turn.question)}
                                                        disabled={busy}
                                                        className="flex shrink-0 items-center gap-1.5 rounded-md px-2 py-0.5 font-medium hover:bg-destructive/10 disabled:opacity-50"
                                                    >
                                                        <RotateCcw className="h-3.5 w-3.5" />
                                                        {t("chat.retry")}
                                                    </button>
                                                </div>
                                            ) : (
                                                <>
                                                    <LiveAnswer
                                                        live={turn.live ?? emptyLive}
                                                        startedAt={turn.startedAt}
                                                        onAnswerNow={answerNow}
                                                    />
                                                    {turn.notice && <p className="mt-2 text-sm text-destructive">{turn.notice}</p>}
                                                </>
                                            )}
                                        </div>
                                    </div>
                                </div>
                            ))}
                        </div>
                    </div>
                )}

                {me.kbs.length > 0 && !loadError && !composerGone && (
                    <div
                        aria-hidden={mode === "search"}
                        onTransitionEnd={() => mode === "search" && setComposerGone(true)}
                        onAnimationEnd={(e) => e.target === e.currentTarget && setComposerEntering(false)}
                        className={cn(
                            "grid transition-[grid-template-rows,opacity,translate] duration-300 ease-in motion-reduce:transition-none",
                            mode === "search"
                                ? "pointer-events-none translate-y-10 grid-rows-[0fr] opacity-0 motion-reduce:hidden"
                                : "grid-rows-[1fr]",
                            composerEntering && "motion-safe:animate-slide-up",
                        )}
                    >
                        <div className={cn("min-h-0", mode === "search" && "overflow-hidden")}>
                            <Composer
                                kbs={me.kbs}
                                facets={facets}
                                facetsLoaded={facetsLoaded}
                                options={options}
                                onOptions={changeOptions}
                                kbLocked={!!conversationId || turns.length > 0 || options.documents.length > 0}
                                followUp={turns.some((turn) => turn.answer && turn.answer.status !== "stopped")}
                                busy={busy}
                                stopping={stopping}
                                onSend={ask}
                                onStop={writing ? stop : null}
                                inputRef={questionBox}
                                scope={scopeSize}
                                openNext={openNext}
                                onOpenNext={setOpenNext}
                                thinkingLevels={me.thinking_levels ?? []}
                                thinkingDefault={me.thinking_default ?? null}
                            />
                        </div>
                    </div>
                )}
            </section>

            {panelOpen && mode === "search" && (
                <SearchPanel
                    result={search.result}
                    selected={search.selected}
                    kb={options.kb}
                    query={search.query}
                    back={search.back}
                    onAsk={(doc) => askAbout(options.kb, [doc])}
                />
            )}
            {panelOpen && mode === "chat" && (
                <DocumentsPanel
                    key={panelTurn?.id ?? 0}
                    kb={panelTurn?.kb}
                    answer={panelTurn?.answer ?? null}
                    focus={panel?.turn === panelTurn?.id ? (panel?.focus ?? null) : null}
                    onAsk={panelTurn ? (doc) => askAbout(panelTurn.kb, [doc]) : undefined}
                />
            )}
        </AppFrame>
    );
}

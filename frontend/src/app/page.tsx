"use client";

import { useEffect, useRef, useState } from "react";
import { PanelRight, SquarePen } from "lucide-react";
import { api, Answer } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/cn";
import { AnswerView } from "@/components/answer-view";
import { Composer, Options } from "@/components/composer";
import { DocumentsPanel } from "@/components/documents-panel";
import { UserMenu } from "@/components/user-menu";

type Turn = { id: number; question: string; kb: string; answer?: Answer; error?: string; seconds?: number };

export default function ChatPage() {
    const { t } = useI18n();
    const { me, logout } = useSession();
    const [turns, setTurns] = useState<Turn[]>([]);
    const [options, setOptions] = useState<Options>({ kb: "", agent: false, includeSuperseded: false });
    const [panel, setPanel] = useState<{ turn: number; focus: string | null } | null>(null);
    const [panelOpen, setPanelOpen] = useState(true);
    const endRef = useRef<HTMLDivElement>(null);
    const nextId = useRef(1);
    const busy = turns.some((turn) => !turn.answer && !turn.error);

    useEffect(() => {
        if (me && !options.kb && me.kbs.length) setOptions((o) => ({ ...o, kb: me.kbs[0].name }));
    }, [me, options.kb]);

    useEffect(() => {
        endRef.current?.scrollIntoView({ behavior: "smooth" });
    }, [turns]);

    if (!me) return null;

    const kbTitle = (name: string) => me.kbs.find((kb) => kb.name === name)?.title ?? name;

    const ask = async (question: string) => {
        const id = nextId.current++;
        setTurns((prev) => [...prev, { id, question, kb: options.kb }]);
        const t0 = performance.now();
        try {
            const answer = await api.answer(question, options.kb, options.agent, options.includeSuperseded);
            const seconds = (performance.now() - t0) / 1000;
            setTurns((prev) => prev.map((turn) => (turn.id === id ? { ...turn, answer, seconds } : turn)));
            setPanel({ turn: id, focus: null });
        } catch (e) {
            const detail = e instanceof Error ? e.message : String(e);
            setTurns((prev) => prev.map((turn) => (turn.id === id ? { ...turn, error: detail } : turn)));
        }
    };

    const newChat = () => {
        setTurns([]);
        setPanel(null);
    };

    const open = (turn: number, focus: string | null) => {
        setPanel({ turn, focus });
        setPanelOpen(true);
    };

    const panelTurn = turns.find((turn) => turn.id === panel?.turn) ?? [...turns].reverse().find((turn) => turn.answer);

    return (
        <main className="flex h-dvh w-full overflow-hidden text-[15px]">
            <nav className="flex w-[264px] shrink-0 flex-col gap-3 border-r border-border bg-muted/40 p-3">
                <div className="flex items-center gap-2 px-2 py-1">
                    <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary text-sm font-semibold text-primary-foreground">L</span>
                    <span className="font-semibold">{t("appName")}</span>
                </div>
                <button
                    type="button"
                    onClick={newChat}
                    className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-sm font-medium shadow-sm hover:bg-muted"
                >
                    <SquarePen className="h-4 w-4" />
                    {t("chat.new")}
                </button>
                <div className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto">
                    {turns.length > 0 && (
                        <>
                            <div className="px-2 pt-2 text-xs text-muted-foreground" title={t("chat.sessionHint")}>
                                {t("chat.session")}
                            </div>
                            {turns.map((turn) => (
                                <button
                                    key={turn.id}
                                    type="button"
                                    onClick={() => turn.answer && open(turn.id, null)}
                                    className={cn(
                                        "truncate rounded-md px-2 py-1.5 text-left text-sm hover:bg-muted",
                                        panelTurn?.id === turn.id && "bg-muted font-medium",
                                    )}
                                >
                                    {turn.question}
                                </button>
                            ))}
                        </>
                    )}
                </div>
                <UserMenu me={me} onLogout={logout} here="chat" />
            </nav>

            <section className="flex h-full min-w-0 flex-1 flex-col">
                <header className="flex h-14 shrink-0 items-center gap-3 border-b border-border px-5">
                    <h1 className="min-w-0 flex-1 truncate font-medium">{turns[0]?.question ?? ""}</h1>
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

                <div className="flex-1 overflow-y-auto px-6 py-8">
                    <div className="mx-auto flex max-w-[760px] flex-col gap-7">
                        {me.kbs.length === 0 && <p className="text-center text-muted-foreground">{t("chat.noKb")}</p>}
                        {me.kbs.length > 0 && turns.length === 0 && <p className="pt-24 text-center text-2xl font-medium">{t("chat.welcome")}</p>}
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
                                                seconds={turn.seconds ?? 0}
                                                active={panelOpen && panelTurn?.id === turn.id}
                                                onOpen={(handle) => open(turn.id, handle ?? null)}
                                            />
                                        ) : turn.error ? (
                                            <p className="rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">
                                                {t("chat.error", { detail: turn.error })}
                                            </p>
                                        ) : (
                                            <p className="flex items-center gap-2 text-sm text-muted-foreground">
                                                <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-foreground" />
                                                {t("chat.thinking")}
                                            </p>
                                        )}
                                    </div>
                                </div>
                            </div>
                        ))}
                        <div ref={endRef} />
                    </div>
                </div>

                {me.kbs.length > 0 && (
                    <Composer kbs={me.kbs} options={options} onOptions={setOptions} kbLocked={turns.length > 0} busy={busy} onSend={ask} />
                )}
            </section>

            {panelOpen && <DocumentsPanel key={panelTurn?.id ?? 0} answer={panelTurn?.answer ?? null} focus={panel?.turn === panelTurn?.id ? panel?.focus ?? null : null} />}
        </main>
    );
}

"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { ArrowLeft, ChevronLeft, ChevronRight, Layers, Search } from "lucide-react";
import { api, Chunk, ChunkPage, Me, Passage } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/cn";
import { fileName, pages } from "@/lib/sources";
import { Button, errorText, input, PageTitle } from "@/components/admin-ui";
import { PassageMarkdown } from "@/components/markdown";
import { UserMenu } from "@/components/user-menu";

const select = "rounded-lg border border-border bg-card px-2 py-1.5 text-sm outline-none focus:border-primary";
const PAGE_SIZE = 20;

/** A passage or chunk: where it is from, its text as Markdown (long ones clamped). */
function PassageCard({ p, head }: { p: Passage; head: string }) {
    const { t } = useI18n();
    const [open, setOpen] = useState(false);
    const long = p.text.length > 600;
    const where = [pages(p) && t("docs.pages", { pages: pages(p)! }), p.attachment].filter(Boolean).join(" · ");
    return (
        <div className="flex flex-col gap-1.5 rounded-xl border border-border bg-card px-4 py-3">
            <div className="flex flex-wrap items-baseline gap-2 text-[13px]">
                <span className="font-mono text-muted-foreground">{head}</span>
                <span className="break-all font-medium">{fileName(p.doc)}</span>
                {where && <span className="text-muted-foreground">{where}</span>}
                {(p.superseded || p.invalid) && (
                    <span className="rounded-full bg-warning-background px-2 text-[12px] text-warning">
                        {t(p.invalid ? "docs.invalid" : "docs.superseded")}
                    </span>
                )}
            </div>
            {p.headings.length > 0 && <div className="text-[12px] text-muted-foreground">{p.headings.join(" › ")}</div>}
            <div
                className={cn(
                    "text-[14px] leading-relaxed [overflow-wrap:break-word]",
                    long && !open && "max-h-40 overflow-hidden [mask-image:linear-gradient(to_bottom,black_70%,transparent)]",
                )}
            >
                <PassageMarkdown text={p.text} quotes={[]} />
            </div>
            {long && (
                <button type="button" onClick={() => setOpen((v) => !v)} className="self-start text-xs font-medium text-primary hover:underline">
                    {open ? t("docs.showLess") : t("docs.showMore")}
                </button>
            )}
        </div>
    );
}

/** The retrieval probe: what the search finds for a query, ranked, with each step's time. */
function Probe({ kb }: { kb: string }) {
    const { t } = useI18n();
    const [query, setQuery] = useState("");
    const [topK, setTopK] = useState(10);
    const [rerank, setRerank] = useState(true);
    const [superseded, setSuperseded] = useState(false);
    const [result, setResult] = useState<{ passages: Passage[]; timings_ms: Record<string, number> } | null>(null);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const run = async (e: FormEvent) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try {
            setResult(await api.retrieve(query.trim(), kb, topK, rerank, superseded));
        } catch (err) {
            setError(errorText(err));
        }
        setBusy(false);
    };

    return (
        <>
            <form onSubmit={run} className="flex flex-col gap-3">
                <input className={input} value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("explore.query")} autoFocus />
                <div className="flex flex-wrap items-center gap-3 text-sm">
                    <label className="flex items-center gap-2">
                        {t("explore.topK")}
                        <select className={select} value={topK} onChange={(e) => setTopK(Number(e.target.value))}>
                            {[5, 10, 20, 50].map((n) => (
                                <option key={n} value={n}>
                                    {n}
                                </option>
                            ))}
                        </select>
                    </label>
                    <label className="flex items-center gap-2">
                        <input type="checkbox" checked={rerank} onChange={(e) => setRerank(e.target.checked)} />
                        {t("explore.rerank")}
                    </label>
                    <label className="flex items-center gap-2">
                        <input type="checkbox" checked={superseded} onChange={(e) => setSuperseded(e.target.checked)} />
                        {t("chat.superseded")}
                    </label>
                    <Button type="submit" disabled={busy || !query.trim()} className="ml-auto">
                        {t("explore.search")}
                    </Button>
                </div>
            </form>
            {error && <p className="text-sm text-destructive">{error}</p>}
            {result && (
                <>
                    <p className="font-mono text-[12px] text-muted-foreground">
                        {Object.entries(result.timings_ms)
                            .map(([k, v]) => `${k} ${Math.round(v)} ms`)
                            .join(" · ")}
                    </p>
                    {result.passages.length === 0 && <p className="text-sm text-muted-foreground">{t("explore.nothing")}</p>}
                    {result.passages.map((p, i) => (
                        <PassageCard key={p.id} p={p} head={`#${i + 1} · ${p.score.toFixed(4)}`} />
                    ))}
                </>
            )}
        </>
    );
}

/** The chunk browser: a KB's chunks as indexed, by document, or those holding some words. */
function Chunks({ kb }: { kb: string }) {
    const { t } = useI18n();
    const [doc, setDoc] = useState("");
    const [text, setText] = useState("");
    const [applied, setApplied] = useState("");
    const [offset, setOffset] = useState(0);
    const [page, setPage] = useState<ChunkPage | null>(null);
    const [documents, setDocuments] = useState<{ doc: string; chunks: number }[]>([]);
    const [error, setError] = useState<string | null>(null);

    const load = useCallback(
        (at: number) =>
            api
                .chunks(kb, { doc, text: applied, offset: at, limit: PAGE_SIZE })
                .then((p) => {
                    setPage(p);
                    setOffset(at);
                    if (!doc && !applied) setDocuments(p.documents);
                    setError(null);
                })
                .catch((e) => setError(errorText(e))),
        [kb, doc, applied],
    );
    useEffect(() => {
        load(0);
    }, [load]);

    return (
        <>
            <form
                onSubmit={(e) => {
                    e.preventDefault();
                    setApplied(text.trim());
                }}
                className="flex flex-wrap items-center gap-2"
            >
                <select className={cn(select, "max-w-md")} value={doc} onChange={(e) => setDoc(e.target.value)} aria-label={t("documents.document")}>
                    <option value="">{t("explore.allDocuments", { count: documents.length })}</option>
                    {documents.map((d) => (
                        <option key={d.doc} value={d.doc}>
                            {fileName(d.doc)} ({d.chunks})
                        </option>
                    ))}
                </select>
                <div className="min-w-64 flex-1">
                    <input className={input} value={text} onChange={(e) => setText(e.target.value)} placeholder={t("explore.words")} />
                </div>
                <Button type="submit" variant="secondary">
                    {t("explore.search")}
                </Button>
            </form>
            {error && <p className="text-sm text-destructive">{error}</p>}
            {page && (
                <div className="flex items-center justify-between text-sm text-muted-foreground">
                    <span>{page.total === 1 ? t("explore.chunkOne") : t("explore.chunkCount", { count: page.total })}</span>
                    {page.total > PAGE_SIZE && (
                        <span className="flex items-center gap-2">
                            {t("log.range", { from: offset + 1, to: Math.min(offset + PAGE_SIZE, page.total), total: page.total })}
                            <button
                                type="button"
                                aria-label={t("log.previous")}
                                disabled={offset === 0}
                                onClick={() => load(Math.max(0, offset - PAGE_SIZE))}
                                className="rounded-lg p-1.5 hover:bg-muted disabled:opacity-40"
                            >
                                <ChevronLeft className="h-4 w-4" />
                            </button>
                            <button
                                type="button"
                                aria-label={t("log.next")}
                                disabled={offset + PAGE_SIZE >= page.total}
                                onClick={() => load(offset + PAGE_SIZE)}
                                className="rounded-lg p-1.5 hover:bg-muted disabled:opacity-40"
                            >
                                <ChevronRight className="h-4 w-4" />
                            </button>
                        </span>
                    )}
                </div>
            )}
            {page?.chunks.map((c: Chunk) => (
                <PassageCard key={c.id} p={c} head={t("explore.chunkHead", { index: c.chunk_index ?? "–", tokens: c.tokens ?? "–" })} />
            ))}
        </>
    );
}

/** Explorer: look into a KB as the search sees it. Every user, on the KBs they read. */
export default function ExplorePage() {
    const { t } = useI18n();
    const { me, logout } = useSession();
    const [tab, setTab] = useState<"probe" | "chunks">("probe");
    const [kb, setKb] = useState("");

    useEffect(() => {
        if (me && !kb && me.kbs.length) setKb(me.kbs[0].name);
    }, [me, kb]);

    if (!me) return null;
    const tabs = [
        { id: "probe", key: "explore.probe", icon: Search },
        { id: "chunks", key: "explore.chunks", icon: Layers },
    ] as const;

    return (
        <main className="flex h-dvh w-full overflow-hidden text-base">
            <nav className="flex w-[264px] shrink-0 flex-col gap-3 border-r border-border bg-muted/40 p-3">
                <div className="flex items-center gap-2 px-2 py-1">
                    <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary text-sm font-semibold text-primary-foreground">L</span>
                    <span className="font-semibold">{t("explore.title")}</span>
                </div>
                <Link
                    href="/"
                    className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-sm font-medium shadow-sm hover:bg-muted"
                >
                    <ArrowLeft className="h-4 w-4" />
                    {t("admin.backToChat")}
                </Link>
                <div className="flex flex-1 flex-col gap-0.5">
                    {tabs.map(({ id, key, icon: Icon }) => (
                        <button
                            key={id}
                            type="button"
                            onClick={() => setTab(id)}
                            aria-current={tab === id ? "page" : undefined}
                            className={cn(
                                "flex items-center gap-2 rounded-lg px-2.5 py-2 text-left text-sm hover:bg-muted",
                                tab === id && "bg-muted font-medium",
                            )}
                        >
                            <Icon className="h-4 w-4 text-muted-foreground" />
                            {t(key)}
                        </button>
                    ))}
                </div>
                <UserMenu me={me as Me} onLogout={logout} here="explore" />
            </nav>
            <section className="flex-1 overflow-y-auto px-6 py-8">
                <div className="mx-auto flex max-w-[880px] flex-col gap-4">
                    <PageTitle
                        title={t(tab === "probe" ? "explore.probe" : "explore.chunks")}
                        hint={t(tab === "probe" ? "explore.probeHint" : "explore.chunksHint")}
                    />
                    {me.kbs.length === 0 ? (
                        <p className="text-muted-foreground">{t("chat.noKb")}</p>
                    ) : (
                        <>
                            <select className={cn(select, "w-fit")} value={kb} onChange={(e) => setKb(e.target.value)} aria-label={t("chat.kb")}>
                                {me.kbs.map((k) => (
                                    <option key={k.name} value={k.name}>
                                        {k.title}
                                    </option>
                                ))}
                            </select>
                            {kb && (tab === "probe" ? <Probe key={kb} kb={kb} /> : <Chunks key={kb} kb={kb} />)}
                        </>
                    )}
                </div>
            </section>
        </main>
    );
}

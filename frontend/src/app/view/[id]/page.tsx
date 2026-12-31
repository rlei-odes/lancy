"use client";

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft, Download, ExternalLink } from "lucide-react";
import { api, ApiError, Claim, DocumentPositions, ParsedPart, Source } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/cn";
import { citations, citedHandles, dmsLinkTarget, dmsUrl, documents, fileName, pages } from "@/lib/sources";
import { errorText } from "@/components/admin-ui";
import { Handle } from "@/components/handle";
import { InlineMarkdown, PassageMarkdown } from "@/components/markdown";
import { ParsedRegion, ParsedView } from "@/components/parsed-view";
import { PdfPages, Region } from "@/components/pdf-pages";
import { Select } from "@/components/select";

/** What the viewer shows: an answer's passages and claims (/view/{answer ID}), or the passages a document search found
 *  in one document (/view/search, its query as the question, no claims); Back returns to the chat or the search. */
type Shown = { kb: string; back: string; question: string; claims: Claim[]; markdown?: string | null; sources: Source[] };

/** One entry of the passage list: a citation (claim and quote, or an open answer's handle) or a passage only read. */
type Entry = { handle: string; source: Source; cited?: boolean; claim?: string; quote?: string };

function EntryButton({ entry, active, note, onClick }: { entry: Entry; active: boolean; note?: string; onClick: () => void }) {
    const { t } = useI18n();
    const where = pages(entry.source);
    return (
        <button
            type="button"
            onClick={onClick}
            aria-current={active ? "true" : undefined}
            className={cn(
                "flex w-full flex-col gap-1 rounded-lg border px-3 py-2 text-left text-[13px]",
                active ? "border-primary bg-primary/5" : "border-transparent hover:bg-muted",
            )}
        >
            <span className="flex items-baseline gap-2 text-[12px] text-muted-foreground">
                <span className="font-mono">
                    <Handle handle={entry.handle} />
                </span>
                {where && <span className="whitespace-nowrap">{t("docs.pages", { pages: where })}</span>}
                {entry.source.headings.length > 0 && <span className="min-w-0 truncate">{entry.source.headings.at(-1)}</span>}
            </span>
            {entry.claim && (
                <span className="line-clamp-3">
                    <InlineMarkdown text={entry.claim} />
                </span>
            )}
            {entry.quote && <span className="line-clamp-3 italic text-muted-foreground">«{entry.quote}»</span>}
            {note && <span className="text-[12px] text-warning">{note}</span>}
        </button>
    );
}

/** The passages as indexed, when there is no page view: the quotes marked, the active one framed. */
function Passages({ entries, active, quotes }: { entries: Entry[]; active: string | null; quotes: Map<string, string[]> }) {
    const refs = useRef(new Map<string, HTMLDivElement>());
    useEffect(() => {
        if (active) refs.current.get(active)?.scrollIntoView({ block: "start", behavior: "smooth" });
    }, [active]);
    const seen = new Set<string>();
    return (
        <div className="mx-auto flex w-full max-w-[880px] flex-col gap-3">
            {entries
                .filter((e) => !seen.has(e.handle) && seen.add(e.handle))
                .map((e) => (
                    <div
                        key={e.handle}
                        ref={(el) => {
                            if (el) refs.current.set(e.handle, el);
                        }}
                        className={cn(
                            "scroll-mt-6 rounded-xl border bg-card px-4 py-3",
                            e.handle === active ? "border-primary ring-2 ring-primary/30" : "border-border",
                        )}
                    >
                        <div className="mb-1 text-[12px] text-muted-foreground">
                            <span className="font-mono">
                                <Handle handle={e.handle} />
                            </span>{" "}
                            {e.source.headings.join(" › ")}
                        </div>
                        <div className="document-text text-[14px] leading-relaxed [overflow-wrap:break-word]">
                            <PassageMarkdown text={e.source.text} quotes={quotes.get(e.handle) ?? []} />
                        </div>
                    </div>
                ))}
        </div>
    );
}

function Viewer() {
    const { t } = useI18n();
    const { id } = useParams<{ id: string }>();
    const params = useSearchParams();
    const router = useRouter();
    const scroller = useRef<HTMLDivElement>(null);
    const [view, setView] = useState<Shown | null>(null);
    const [positions, setPositions] = useState<DocumentPositions | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [pdfError, setPdfError] = useState<string | null>(null);
    const [located, setLocated] = useState<Set<string> | null>(null);
    // The document as Docling parsed it; "missing" when the parse cache does not hold it here.
    const [parsed, setParsed] = useState<ParsedPart[] | "missing" | null>(null);
    const [mode, setMode] = useState<"original" | "parsed">("original");
    // Without a session, the login page (useSession), not "401" as the answer's error.
    const { me } = useSession();

    useEffect(() => {
        if (!me) return;
        if (id === "search") {
            const kb = params.get("kb") ?? "";
            const back = params.get("back") ?? "";
            const safeBack = back === "/search" || back.startsWith("/search/") || back.startsWith("/search?") ? back : "/search";
            const question = params.get("q") ?? "";
            const ids = params.getAll("ids");
            if (!ids.length) {
                setView({ kb, back: safeBack, question, claims: [], sources: [] });
                return;
            }
            api.passages(kb, ids)
                .then((found) =>
                    setView({
                        kb,
                        back: safeBack,
                        question,
                        claims: [],
                        sources: found.map((p, i) => ({ ...p, handle: `#${i + 1}` })),
                    }),
                )
                .catch((e) => setError(errorText(e)));
            return;
        }
        api.answerView(id)
            .then((v) =>
                setView({
                    kb: v.kb,
                    back: v.conversation_id ? `/c/${v.conversation_id}` : "/",
                    question: v.answer.question,
                    claims: v.answer.claims,
                    markdown: v.answer.markdown,
                    sources: v.answer.sources,
                }),
            )
            .catch((e) => setError(errorText(e)));
        // The search's passages are read once; moving between them changes only `cite`.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [id, me]);

    const groups = useMemo(() => (view ? documents(view) : []), [view]);
    const quotes = useMemo(() => (view ? citations(view) : new Map<string, string[]>()), [view]);
    const doc = params.get("doc") ?? groups.find((g) => g.cited > 0)?.doc ?? groups[0]?.doc ?? null;
    // A document found by its name alone has no passages: shown all the same.
    const group = groups.find((g) => g.doc === doc) ?? (doc && view ? { doc, passages: [], cited: 0 } : undefined);

    useEffect(() => {
        if (!view || !doc) return;
        setPositions(null);
        setPdfError(null);
        setLocated(null);
        setParsed(null);
        setMode(/\.pdf$/i.test(doc) ? "original" : "parsed");
        api.positions(view.kb, doc)
            .then(setPositions)
            .catch((e) => setError(errorText(e)));
        api.parsed(view.kb, doc)
            .then(setParsed)
            .catch((e) => (e instanceof ApiError && e.status === 404 ? setParsed("missing") : setError(errorText(e))));
    }, [view, doc]);

    // Citations in claim order (or inline handle order for open answers), then the passages only read.
    const entries = useMemo<Entry[]>(() => {
        if (!view || !group) return [];
        const bySource = new Map(group.passages.map((s) => [s.handle, s]));
        const claimCited: Entry[] = view.claims.flatMap((c) =>
            c.citations
                .filter((x) => bySource.has(x.source))
                .map((x) => ({ handle: x.source, source: bySource.get(x.source)!, cited: true, claim: c.text, quote: x.quote })),
        );
        const seen = new Set(claimCited.map((e) => e.handle));
        const openCited: Entry[] = citedHandles(view.markdown ?? "")
            .filter((h) => bySource.has(h) && !seen.has(h))
            .map((h) => {
                seen.add(h);
                return { handle: h, source: bySource.get(h)!, cited: true };
            });
        const cited = [...claimCited, ...openCited];
        return [...cited, ...group.passages.filter((s) => !seen.has(s.handle)).map((s) => ({ handle: s.handle, source: s }))];
    }, [view, group]);
    const citedCount = entries.filter((e) => e.cited).length;

    const order = useMemo(() => [...new Set(entries.map((e) => e.handle))], [entries]);
    const active = params.get("cite") ?? order[0] ?? null;

    const go = useCallback(
        (next: { doc?: string; cite?: string | null }) => {
            // Keeps the rest of the address (a search's KB, query and passages).
            const q = new URLSearchParams(params);
            const d = next.doc ?? doc;
            if (d) q.set("doc", d);
            const c = next.cite === undefined ? active : next.cite;
            if (c) q.set("cite", c);
            else q.delete("cite");
            router.replace(`/view/${encodeURIComponent(id)}?${q}`, { scroll: false });
        },
        [router, id, doc, active, params],
    );

    const back = view?.back ?? "/";

    useEffect(() => {
        const onKey = (e: KeyboardEvent) => {
            if (e.defaultPrevented || (e.target instanceof HTMLElement && ["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName)))
                return;
            // Arrow keys inside an open list move in the list, not between passages.
            if (e.target instanceof HTMLElement && e.target.getAttribute("aria-expanded") === "true") return;
            const i = active ? order.indexOf(active) : -1;
            if (e.key === "ArrowDown" || e.key === "j") {
                e.preventDefault();
                if (i < order.length - 1) go({ cite: order[i + 1] });
            } else if (e.key === "ArrowUp" || e.key === "k") {
                e.preventDefault();
                if (i > 0) go({ cite: order[i - 1] });
            } else if (e.key === "Escape") {
                router.push(back);
            }
        };
        window.addEventListener("keydown", onKey);
        return () => window.removeEventListener("keydown", onKey);
    }, [order, active, go, router, back]);

    const chunks = useMemo(() => new Map(positions?.chunks.map((c) => [c.id, c]) ?? []), [positions]);
    const regions = useMemo<Region[]>(
        () =>
            (group?.passages ?? [])
                .filter((s) => !s.attachment)
                .map((s) => ({
                    id: s.handle,
                    pageStart: s.page_start,
                    boxes: chunks.get(s.id)?.boxes ?? [],
                    quotes: quotes.get(s.handle) ?? [],
                })),
        [group, chunks, quotes],
    );
    const parsedRegions = useMemo<ParsedRegion[]>(
        () =>
            (group?.passages ?? []).map((s) => ({
                id: s.handle,
                part: s.attachment ?? "",
                refs: chunks.get(s.id)?.refs ?? [],
                quotes: quotes.get(s.handle) ?? [],
            })),
        [group, chunks, quotes],
    );

    if (error) {
        return (
            <main className="flex h-dvh flex-col items-center justify-center gap-3 text-sm">
                <p className="text-destructive">{error}</p>
                <Link href="/" className="text-primary hover:underline">
                    {t("admin.backToChat")}
                </Link>
            </main>
        );
    }
    if (!view || !group || !doc) return null;

    const first = group.passages[0];
    // The PDF's pages, or the document as parsed (other formats, and PDFs on request), or the passages as indexed.
    const pdfReady = positions !== null && positions.original && /\.pdf$/i.test(doc) && !pdfError;
    const parsedReady = Array.isArray(parsed);
    const shown = !positions
        ? null
        : pdfReady && mode === "original"
          ? "pdf"
          : parsedReady
            ? "parsed"
            : parsed === null
              ? null
              : "passages";
    const notice =
        pdfError && shown !== "pdf"
            ? t("viewer.failed", { error: pdfError })
            : shown !== "passages"
              ? null
              : !positions!.original
                ? t("viewer.noOriginal")
                : t("viewer.noParsed");
    const noteFor = (e: Entry) => {
        if (e.claim === undefined || shown === "passages" || shown === null) return undefined;
        const c = chunks.get(e.source.id);
        if (shown === "pdf" ? !c?.boxes.length : !c?.refs.length) return t("viewer.noBoxes");
        if (located && !located.has(e.handle)) return t("viewer.quoteNotFound");
        return undefined;
    };
    const switchMode = (m: "original" | "parsed") => {
        setLocated(null);
        setMode(m);
    };

    return (
        <main className="flex h-dvh flex-col overflow-hidden text-base">
            <header className="flex flex-wrap items-center gap-3 border-b border-border bg-card px-4 py-2.5">
                <Link
                    href={back}
                    className="flex items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-sm font-medium hover:bg-muted"
                >
                    <ArrowLeft className="h-4 w-4" />
                    {t(id === "search" ? "viewer.backToSearch" : "admin.backToChat")}
                </Link>
                <div className="flex min-w-0 flex-1 flex-col">
                    <span className="truncate font-semibold">{fileName(doc)}</span>
                    {first && (
                        <span className="flex flex-wrap items-center gap-2 text-[12px] text-muted-foreground">
                            {first.doc_id && <span>{first.doc_id}</span>}
                            {first.revision && <span>{t("docs.revision", { revision: first.revision })}</span>}
                            {(first.superseded || first.invalid) && (
                                <span className="rounded-full bg-warning-background px-2 font-medium text-warning">
                                    {t(first.invalid ? "docs.invalid" : "docs.superseded")}
                                </span>
                            )}
                        </span>
                    )}
                </div>
                {groups.length > 1 && (
                    <Select
                        className="w-72 max-w-full"
                        value={doc}
                        label={t("viewer.document")}
                        onChange={(d) => go({ doc: d, cite: null })}
                        options={groups.map((g) => ({
                            value: g.doc,
                            label: fileName(g.doc) + (g.cited ? ` · ${t("docs.cited")} ${g.cited}` : ""),
                        }))}
                    />
                )}
                {pdfReady && parsedReady && (
                    <div role="radiogroup" aria-label={t("viewer.mode")} className="flex gap-1 rounded-lg bg-muted p-1 text-[13px]">
                        {(["original", "parsed"] as const).map((m) => (
                            <button
                                key={m}
                                type="button"
                                role="radio"
                                aria-checked={mode === m}
                                onClick={() => switchMode(m)}
                                className={cn(
                                    "rounded-md px-3 py-1",
                                    mode === m ? "bg-card font-medium shadow-sm" : "text-muted-foreground hover:text-foreground",
                                )}
                            >
                                {t(m === "original" ? "viewer.original" : "viewer.asParsed")}
                            </button>
                        ))}
                    </div>
                )}
                {first && dmsUrl(first) && (
                    <a
                        href={dmsUrl(first)!}
                        {...dmsLinkTarget(dmsUrl(first)!)}
                        className="flex items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-sm font-medium hover:bg-muted"
                    >
                        <ExternalLink className="h-4 w-4" />
                        {t("docs.openInDms")}
                    </a>
                )}
                {positions?.original && (
                    <a
                        href={api.fileUrl(view.kb, doc, true)}
                        className="flex items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-sm font-medium hover:bg-muted"
                    >
                        <Download className="h-4 w-4" />
                        {t("viewer.download")}
                    </a>
                )}
            </header>
            <div className="flex min-h-0 flex-1 flex-col md:flex-row">
                <aside className="flex max-h-56 shrink-0 flex-col gap-4 overflow-y-auto border-b border-border bg-card p-3 md:max-h-none md:w-[340px] md:border-b-0 md:border-r">
                    <div className="px-1 text-[13px]">
                        <div className="text-[12px] text-muted-foreground">{t(id === "search" ? "search.title" : "viewer.question")}</div>
                        <div className="font-medium">{view.question}</div>
                    </div>
                    {citedCount > 0 && (
                        <section className="flex flex-col gap-1">
                            <h2 className="px-1 text-[12px] font-semibold uppercase tracking-wide text-muted-foreground">
                                {t("viewer.cited")}
                            </h2>
                            {entries
                                .filter((e) => e.cited)
                                .map((e, i) => (
                                    <EntryButton
                                        key={`${e.handle}-${i}`}
                                        entry={e}
                                        active={e.handle === active}
                                        note={noteFor(e)}
                                        onClick={() => go({ cite: e.handle })}
                                    />
                                ))}
                        </section>
                    )}
                    {entries.length > citedCount && (
                        <section className="flex flex-col gap-1">
                            <h2 className="px-1 text-[12px] font-semibold uppercase tracking-wide text-muted-foreground">
                                {t(id === "search" ? "viewer.foundBySearch" : "viewer.alsoRead")}
                            </h2>
                            {entries
                                .filter((e) => !e.cited)
                                .map((e) => (
                                    <EntryButton
                                        key={e.handle}
                                        entry={e}
                                        active={e.handle === active}
                                        onClick={() => go({ cite: e.handle })}
                                    />
                                ))}
                        </section>
                    )}
                    <p className="mt-auto hidden px-1 text-[11px] text-muted-foreground md:block">{t("viewer.keys")}</p>
                </aside>
                <section ref={scroller} className="relative min-h-0 flex-1 overflow-y-auto bg-muted/50 px-4 py-6">
                    {notice && (
                        <p className="mx-auto mb-4 max-w-[880px] rounded-lg bg-warning-background px-3 py-2 text-sm text-warning">
                            {notice}
                        </p>
                    )}
                    {shown === "pdf" && (
                        <PdfPages
                            // A fresh component per document: its page texts and drawn pages belong to one PDF.
                            key={doc}
                            url={api.fileUrl(view.kb, doc)}
                            regions={regions}
                            active={active}
                            scroller={scroller}
                            onFailed={setPdfError}
                            onLocated={setLocated}
                        />
                    )}
                    {shown === "parsed" && (
                        <ParsedView
                            parts={parsed as ParsedPart[]}
                            regions={parsedRegions}
                            active={active}
                            scroller={scroller}
                            onLocated={setLocated}
                        />
                    )}
                    {shown === "passages" && <Passages entries={entries} active={active} quotes={quotes} />}
                </section>
            </div>
        </main>
    );
}

/** The citation viewer: one answer's passages in one of its documents, or a document search's passages in one document,
 *  on the document's pages or as Docling parsed it. */
export default function ViewerPage() {
    return (
        <Suspense>
            <Viewer />
        </Suspense>
    );
}

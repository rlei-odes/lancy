"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Database, ExternalLink, FileSearch, FileText, Maximize2, MessageSquare, MessageSquarePlus, Search, X } from "lucide-react";
import { api, DocumentHit, DocumentSearch, Facet, Filters, Kb, MAX_SCOPE_DOCUMENTS } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { formatDate } from "@/lib/dates";
import { dmsLinkTarget, dmsUrl, fileName, markedWords, snippet } from "@/lib/sources";
import { Button, errorText } from "@/components/admin-ui";
import { Options } from "@/components/composer";
import { Passage } from "@/components/documents-panel";
import { FilterButton } from "@/components/filter-bar";
import { LoadingState } from "@/components/loading-state";
import { Select } from "@/components/select";

/** A search inquiry's address: the query and its options, so Back, reload and a shared link show the same search. */
export function searchHref(query: string, options: Options): string {
    const q = new URLSearchParams({ kb: options.kb });
    if (query) q.set("q", query);
    if (Object.keys(options.filters).length) q.set("f", JSON.stringify(options.filters));
    if (options.includeSuperseded) q.set("old", "1");
    return `/search?${q}`;
}

/** The search the address names; null without a query. */
function asked(params: URLSearchParams): { query: string; kb: string; filters: Filters; includeSuperseded: boolean } | null {
    const query = params.get("q")?.trim();
    const kb = params.get("kb");
    if (!query || !kb) return null;
    let filters: Filters = {};
    try {
        filters = JSON.parse(params.get("f") ?? "{}");
    } catch {
        // A hand-edited address: search without the filter rather than not at all.
    }
    return { query, kb, filters, includeSuperseded: params.get("old") === "1" };
}

/** The search inquiry's state: it runs the search its address names, and keeps which document is selected. */
export function useDocSearch(active: boolean, onOptions: (o: Pick<Options, "kb" | "filters" | "includeSuperseded">) => void) {
    const params = useSearchParams();
    const key = active ? params.toString() : "";
    const [result, setResult] = useState<{ key: string; query: string; data: DocumentSearch } | null>(null);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [selected, setSelected] = useState<string | null>(null);
    // The documents checked to ask about, at most MAX_SCOPE_DOCUMENTS; a new search starts with none.
    const [checked, setChecked] = useState<string[]>([]);
    const latest = useRef("");

    useEffect(() => {
        const search = active ? asked(new URLSearchParams(key)) : null;
        latest.current = key;
        setSelected(null);
        setChecked([]);
        setError(null);
        if (!search) {
            setResult(null);
            setBusy(false);
            return;
        }
        onOptions({ kb: search.kb, filters: search.filters, includeSuperseded: search.includeSuperseded });
        setBusy(true);
        api.searchDocuments(search.query, search.kb, search.includeSuperseded, search.filters)
            .then((data) => {
                if (latest.current !== key) return;
                setResult({ key, query: search.query, data });
                setSelected(data.documents[0]?.doc ?? data.named[0]?.doc ?? null);
            })
            .catch((e) => latest.current === key && setError(errorText(e)))
            .finally(() => latest.current === key && setBusy(false));
        // onOptions is the chat's setter, stable; the search follows the address alone.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [key, active]);

    const query = asked(new URLSearchParams(key))?.query ?? "";
    const check = (doc: string, on: boolean) =>
        setChecked((c) => (on ? (c.includes(doc) || c.length >= MAX_SCOPE_DOCUMENTS ? c : [...c, doc]) : c.filter((d) => d !== doc)));
    return {
        query,
        result: result?.key === key ? result.data : null,
        busy,
        error,
        selected,
        select: setSelected,
        checked,
        check,
        back: `/search?${key}`,
    };
}

/** The two kinds of inquiry, offered while the new one is still empty. */
export function InquiryChoice({
    mode,
    hidden = false,
    onAsk,
    onSearch,
}: {
    mode: "chat" | "search";
    hidden?: boolean;
    onAsk: () => void;
    onSearch: () => void;
}) {
    const { t } = useI18n();
    if (hidden) return null;
    const choices = [
        { id: "chat", icon: MessageSquare, label: t("inquiry.ask"), hint: t("inquiry.askHint"), onClick: onAsk },
        { id: "search", icon: FileSearch, label: t("inquiry.search"), hint: t("inquiry.searchHint"), onClick: onSearch },
    ] as const;
    return (
        <div className="mx-auto grid w-full max-w-[560px] grid-cols-2 gap-3">
            {choices.map(({ id, icon: Icon, label, hint, onClick }) => (
                <button
                    key={id}
                    type="button"
                    onClick={onClick}
                    aria-pressed={mode === id}
                    className={cn(
                        "flex flex-col gap-1.5 rounded-xl border px-4 py-3.5 text-left transition-colors",
                        mode === id
                            ? "border-primary bg-primary/5 ring-2 ring-primary/20"
                            : "border-border bg-card hover:border-primary/50",
                    )}
                >
                    <span className={cn("flex items-center gap-2 font-medium", mode === id && "text-primary")}>
                        <Icon className="h-[18px] w-[18px]" />
                        {label}
                    </span>
                    <span className="text-[13px] leading-snug text-muted-foreground">{hint}</span>
                </button>
            ))}
        </div>
    );
}

/** The search box at the top: words, knowledge base, filters, superseded; it drops in when the search inquiry opens and,
 *  `leaving` when the inquiry turns to a question, lifts out, then `onLeft`. */
export function SearchBar({
    kbs,
    facets,
    facetsLoaded,
    options,
    onOptions,
    initial,
    busy,
    onSearch,
    leaving = false,
    onLeft,
}: {
    kbs: Kb[];
    facets: Facet[];
    facetsLoaded: boolean;
    options: Options;
    onOptions: (o: Options) => void;
    initial: string;
    busy: boolean;
    onSearch: (query: string) => void;
    leaving?: boolean;
    onLeft?: () => void;
}) {
    const { t } = useI18n();
    const [text, setText] = useState(initial);
    useEffect(() => setText(initial), [initial]);

    const submit = (e: FormEvent) => {
        e.preventDefault();
        if (text.trim() && options.kb) onSearch(text.trim());
    };

    return (
        // Its own layer above the results (its animation and the cards' each make one), so its menus open over the cards.
        <form
            onSubmit={submit}
            onAnimationEnd={(e) => leaving && e.target === e.currentTarget && onLeft?.()}
            className={cn(
                "relative z-20 shrink-0 border-b border-border px-6 py-4",
                leaving ? "pointer-events-none motion-safe:animate-lift-out motion-reduce:hidden" : "motion-safe:animate-drop-in",
            )}
        >
            <div className="mx-auto flex max-w-[860px] flex-col gap-2.5">
                <div className="flex items-center gap-2 rounded-2xl border border-border bg-card px-4 shadow-sm focus-within:border-primary">
                    <Search className="h-5 w-5 shrink-0 text-muted-foreground" />
                    <input
                        autoFocus
                        value={text}
                        onChange={(e) => setText(e.target.value)}
                        placeholder={t("search.placeholder")}
                        aria-label={t("search.placeholder")}
                        className="h-12 min-w-0 flex-1 bg-transparent outline-none"
                    />
                    <Button type="submit" busy={busy} disabled={!text.trim() || !options.kb} className="h-9 shrink-0">
                        {t("search.submit")}
                    </Button>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                    <div className="flex h-8 items-center rounded-lg border border-border px-2 text-[13px]" title={t("chat.kb")}>
                        <Select
                            bare
                            className="h-full"
                            value={options.kb}
                            onChange={(kb) => onOptions({ ...options, kb, filters: {} })}
                            options={kbs.map((kb) => ({ value: kb.name, label: kb.title }))}
                            label={t("chat.kb")}
                            icon={<Database className="h-4 w-4 shrink-0 text-muted-foreground" />}
                        />
                    </div>
                    <FilterButton
                        facets={facets}
                        loaded={facetsLoaded}
                        value={options.filters}
                        onChange={(filters) => onOptions({ ...options, filters })}
                        locked={false}
                    />
                    <button
                        type="button"
                        role="switch"
                        aria-checked={options.includeSuperseded}
                        title={t("chat.supersededHint")}
                        onClick={() => onOptions({ ...options, includeSuperseded: !options.includeSuperseded })}
                        className={cn(
                            "flex h-8 items-center gap-2 rounded-lg border px-2.5 text-[13px]",
                            options.includeSuperseded
                                ? "border-primary bg-primary/10 text-primary"
                                : "border-border text-muted-foreground hover:bg-muted",
                        )}
                    >
                        <span className={cn("h-2 w-2 rounded-full", options.includeSuperseded ? "bg-primary" : "bg-muted-foreground/50")} />
                        {t("chat.superseded")}
                    </button>
                </div>
            </div>
        </form>
    );
}

/** The card's title: the document's title where it has its own, else the file name; the file name below when it differs. */
function names(hit: DocumentHit): { title: string; file: string | null } {
    const file = fileName(hit.doc);
    const stem = file.replace(/\.[^.]+$/, "");
    const title = hit.doc_title?.trim();
    return title && title !== file && title !== stem ? { title, file } : { title: file, file: null };
}

/** The document's identity in small chips: type, DMS ID and revision, release date, superseded. */
function Facts({ hit }: { hit: DocumentHit }) {
    const { t } = useI18n();
    const chip = "rounded-md bg-muted px-1.5 py-px text-[12px] text-muted-foreground";
    return (
        <span className="flex flex-wrap items-center gap-1.5">
            {hit.document_type && <span className={cn(chip, "font-medium text-foreground/80")}>{hit.document_type}</span>}
            {hit.doc_id && (
                <span className={cn(chip, "font-mono")}>
                    {hit.doc_id}
                    {hit.revision && ` · ${t("docs.revision", { revision: hit.revision })}`}
                </span>
            )}
            {!hit.doc_id && hit.revision && <span className={chip}>{t("docs.revision", { revision: hit.revision })}</span>}
            {hit.document_released_at && <span className={chip}>{formatDate(hit.document_released_at)}</span>}
            {(hit.superseded || hit.invalid) && (
                <span className="rounded-full bg-warning-background px-2 text-[12px] font-medium text-warning">
                    {t(hit.invalid ? "docs.invalid" : "docs.superseded")}
                </span>
            )}
        </span>
    );
}

/** Which searches found the document, as the probe colours them. */
function FoundBy({ hit }: { hit: DocumentHit }) {
    const { t } = useI18n();
    return (
        <span className="flex gap-1">
            {hit.found_by.map((by) => (
                <span
                    key={by}
                    title={t(by === "keyword" ? "search.byKeyword" : "search.byVector")}
                    className={cn("h-2 w-2 rounded-full", by === "keyword" ? "bg-keyword" : "bg-vector")}
                />
            ))}
        </span>
    );
}

// The cards rise one after another; past the first ten, together with the tenth.
const DELAYS = [
    "[animation-delay:0ms]",
    "[animation-delay:40ms]",
    "[animation-delay:80ms]",
    "[animation-delay:120ms]",
    "[animation-delay:160ms]",
    "[animation-delay:200ms]",
    "[animation-delay:240ms]",
    "[animation-delay:280ms]",
    "[animation-delay:320ms]",
    "[animation-delay:360ms]",
];

/** One found document: its name and facts, the best passage's heading and words, how many passages; a click selects it. */
function ResultCard({
    hit,
    index,
    selected,
    onSelect,
    checked,
    checkable,
    onCheck,
}: {
    hit: DocumentHit;
    index: number;
    selected: boolean;
    onSelect: () => void;
    checked: boolean;
    checkable: boolean;
    onCheck: (on: boolean) => void;
}) {
    const { t } = useI18n();
    const { title, file } = names(hit);
    const best = hit.passages[0];
    const url = dmsUrl(hit);
    const heading = best?.headings.at(-1);
    return (
        <article
            className={cn(
                "group relative rounded-xl border bg-card px-4 py-3 transition-colors motion-safe:animate-rise",
                DELAYS[Math.min(index, DELAYS.length - 1)],
                selected ? "border-primary ring-2 ring-primary/20" : "border-border hover:border-primary/50",
            )}
        >
            <button type="button" onClick={onSelect} aria-pressed={selected} className="flex w-full flex-col gap-1.5 text-left">
                <span className="flex items-start gap-2.5 pr-8">
                    {/* Room for the checkbox, which sits outside this button. */}
                    <span className="h-[18px] w-[18px] shrink-0" aria-hidden />
                    <span className="flex min-w-0 flex-1 flex-col gap-1">
                        <span className="break-words font-medium leading-snug">{title}</span>
                        {file && <span className="break-all text-[12px] text-muted-foreground">{file}</span>}
                        <Facts hit={hit} />
                    </span>
                </span>
                {best && (
                    <span className="flex flex-col gap-0.5 pl-[28px] text-[13px] leading-relaxed">
                        {heading && <span className="font-medium text-foreground/80">{heading}</span>}
                        <span className="line-clamp-2 text-muted-foreground">
                            {markedWords(snippet(best.text, best.headings), hit.matched_terms).map((part, i) =>
                                part.quote ? (
                                    <mark key={i} className="rounded-sm bg-mark text-foreground">
                                        {part.text}
                                    </mark>
                                ) : (
                                    part.text
                                ),
                            )}
                        </span>
                    </span>
                )}
                <span className="flex items-center gap-2 pl-[28px] text-[12px] text-muted-foreground">
                    <FoundBy hit={hit} />
                    {hit.passages.length === 1 ? t("docs.passage") : t("docs.passages", { count: hit.passages.length })}
                </span>
            </button>
            <input
                type="checkbox"
                checked={checked}
                disabled={!checked && !checkable}
                onChange={(e) => onCheck(e.target.checked)}
                aria-label={t("scope.check", { name: names(hit).title })}
                title={!checked && !checkable ? t("scope.max", { count: MAX_SCOPE_DOCUMENTS }) : t("scope.checkHint")}
                className="absolute left-4 top-[15px] h-[18px] w-[18px] cursor-pointer accent-primary disabled:cursor-not-allowed"
            />
            {url && (
                <a
                    href={url}
                    {...dmsLinkTarget(url)}
                    title={t("docs.openInDms")}
                    aria-label={t("docs.openInDms")}
                    className="absolute right-2 top-2 rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-primary"
                >
                    <ExternalLink className="h-4 w-4" />
                </a>
            )}
        </article>
    );
}

/** The search's results: what it ran over, the documents the query names, then the documents found, best first. */
export function SearchResults({
    result,
    busy,
    error,
    selected,
    onSelect,
    checked,
    onCheck,
    onAsk,
}: {
    result: DocumentSearch | null;
    busy: boolean;
    error: string | null;
    selected: string | null;
    onSelect: (doc: string) => void;
    checked: string[];
    onCheck: (doc: string, on: boolean) => void;
    onAsk: (documents: string[]) => void;
}) {
    const { t } = useI18n();
    if (error) return <p className="text-sm text-destructive">{error}</p>;
    if (busy) return <LoadingState text={t("search.searching")} className="justify-center pt-16" />;
    if (!result) return null;
    const seconds = Object.values(result.timings_ms).reduce((a, b) => a + b, 0) / 1000;
    return (
        <div className="flex flex-col gap-3">
            <p className="font-mono text-[12px] text-muted-foreground motion-safe:animate-rise">
                {t(result.documents.length === 1 ? "search.summaryOne" : "search.summary", {
                    count: result.documents.length,
                    candidates: result.candidates,
                })}{" "}
                · {seconds.toFixed(1)} s
            </p>
            {result.named.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5 motion-safe:animate-rise" title={t("search.namedHint")}>
                    <span className="text-[12px] text-muted-foreground">{t("search.named")}</span>
                    {result.named.map((hit) => (
                        <button
                            key={hit.doc}
                            type="button"
                            onClick={() => onSelect(hit.doc)}
                            aria-pressed={selected === hit.doc}
                            className={cn(
                                "flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[12px]",
                                selected === hit.doc ? "border-primary text-primary" : "border-border hover:border-primary/50",
                            )}
                        >
                            <FileText className="h-3.5 w-3.5" />
                            {fileName(hit.doc)}
                        </button>
                    ))}
                </div>
            )}
            {result.documents.length === 0 && <p className="pt-10 text-center text-muted-foreground">{t("search.nothing")}</p>}
            {result.documents.map((hit, i) => (
                <ResultCard
                    key={hit.doc}
                    hit={hit}
                    index={i}
                    selected={selected === hit.doc}
                    onSelect={() => onSelect(hit.doc)}
                    checked={checked.includes(hit.doc)}
                    checkable={checked.length < MAX_SCOPE_DOCUMENTS}
                    onCheck={(on) => onCheck(hit.doc, on)}
                />
            ))}
            {checked.length > 0 && (
                <div className="sticky bottom-4 z-10 mx-auto flex items-center gap-3 rounded-xl border border-border bg-card px-4 py-2.5 shadow-lg motion-safe:animate-rise">
                    <span className="text-[13px] text-muted-foreground">
                        {t("scope.chosen", { count: checked.length, max: MAX_SCOPE_DOCUMENTS })}
                    </span>
                    <Button onClick={() => onAsk(checked)}>
                        <MessageSquarePlus className="h-4 w-4" aria-hidden />
                        {checked.length === 1 ? t("scope.askOne") : t("scope.ask")}
                    </Button>
                    <button
                        type="button"
                        onClick={() => checked.forEach((doc) => onCheck(doc, false))}
                        title={t("scope.clear")}
                        aria-label={t("scope.clear")}
                        className="rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                    >
                        <X className="h-4 w-4" />
                    </button>
                </div>
            )}
        </div>
    );
}

/** The viewer on one document of a search, at its found passages; Back returns to the search. */
function viewerHref(kb: string, query: string, hit: DocumentHit, back: string, cite?: string): string {
    const q = new URLSearchParams({ kb, q: query, doc: hit.doc, back });
    for (const p of hit.passages) q.append("ids", p.id);
    if (cite) q.set("cite", cite);
    return `/view/search?${q}`;
}

/** The selected document beside the results: its facts and links, and the passages the search found in it, best first. */
export function SearchPanel({
    result,
    selected,
    kb,
    query,
    back,
    onAsk,
}: {
    result: DocumentSearch | null;
    selected: string | null;
    kb: string;
    query: string;
    back: string;
    onAsk: (doc: string) => void;
}) {
    const { t } = useI18n();
    const hit = result?.documents.find((d) => d.doc === selected) ?? result?.named.find((d) => d.doc === selected);
    if (!hit) {
        return (
            <aside className="hidden w-[400px] shrink-0 flex-col border-l border-border bg-card lg:flex">
                <div className="p-5 text-sm text-muted-foreground">{t(result ? "search.pick" : "search.panelEmpty")}</div>
            </aside>
        );
    }
    const { title, file } = names(hit);
    const url = dmsUrl(hit);
    return (
        <aside className="hidden w-[400px] shrink-0 flex-col border-l border-border bg-card lg:flex">
            <header key={hit.doc} className="flex flex-col gap-2 border-b border-border px-5 py-4 motion-safe:animate-rise">
                <div className="flex items-start gap-2">
                    <h2 className="min-w-0 flex-1 break-words font-semibold leading-snug">{title}</h2>
                    <button
                        type="button"
                        onClick={() => onAsk(hit.doc)}
                        title={t("scope.askOne")}
                        aria-label={t("scope.askOne")}
                        className="-my-1 shrink-0 rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-primary"
                    >
                        <MessageSquarePlus className="h-4 w-4" />
                    </button>
                    {url && (
                        <a
                            href={url}
                            {...dmsLinkTarget(url)}
                            title={t("docs.openInDms")}
                            aria-label={t("docs.openInDms")}
                            className="-my-1 shrink-0 rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-primary"
                        >
                            <ExternalLink className="h-4 w-4" />
                        </a>
                    )}
                    <Link
                        href={viewerHref(kb, query, hit, back)}
                        title={t("viewer.open")}
                        aria-label={t("viewer.open")}
                        className="-my-1 shrink-0 rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-primary"
                    >
                        <Maximize2 className="h-4 w-4" />
                    </Link>
                </div>
                {file && <span className="break-all text-[12px] text-muted-foreground">{file}</span>}
                <Facts hit={hit} />
            </header>
            <div key={`${hit.doc}-passages`} className="flex flex-1 flex-col gap-2 overflow-y-auto p-4">
                {hit.passages.length === 0 && <p className="text-sm text-muted-foreground">{t("search.namedOnly")}</p>}
                {hit.passages.map((p, i) => (
                    <div key={p.id} className={cn("motion-safe:animate-rise", DELAYS[Math.min(i, DELAYS.length - 1)])}>
                        <Passage
                            source={{
                                ...p,
                                handle: `#${i + 1}`,
                                doc_id: p.doc_id ?? null,
                                revision: p.revision ?? null,
                                version: p.version ?? null,
                            }}
                            quotes={undefined}
                            words={p.matched_terms}
                            focused={false}
                            href={viewerHref(kb, query, hit, back, `#${i + 1}`)}
                        />
                    </div>
                ))}
            </div>
        </aside>
    );
}

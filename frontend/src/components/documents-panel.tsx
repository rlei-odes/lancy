"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ChevronDown, ChevronRight, ExternalLink, Maximize2, MessageSquarePlus } from "lucide-react";
import { Answer, Source } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { alsoIn, citations, dmsLinkTarget, dmsUrl, documents, fileName, pages } from "@/lib/sources";
import { Handle } from "@/components/handle";
import { PassageMarkdown } from "@/components/markdown";

/** Shown whole up to this length; longer passages start clamped. */
const CLAMP_CHARS = 420;

/** The citation viewer on this answer, at a document and optionally one passage.
 *  Synthetic `entity:<type>:<key>` sources open the Entity Timeline instead. */
const viewerHref = (answerId: string, doc: string, handle?: string, kb?: string) => {
    if (doc.startsWith("entity:")) {
        const rest = doc.slice("entity:".length);
        const sep = rest.indexOf(":");
        if (sep > 0) {
            const type = rest.slice(0, sep);
            const key = rest.slice(sep + 1);
            const q = kb ? `?kb=${encodeURIComponent(kb)}` : "";
            return `/entities/${encodeURIComponent(type)}/${encodeURIComponent(key)}${q}`;
        }
    }
    return `/view/${encodeURIComponent(answerId)}?${new URLSearchParams({ doc, ...(handle ? { cite: handle } : {}) })}`;
};

/** One passage: where it is, its text (long ones clamped) with its quotes marked, or the words a search matched (`words`). */
export function Passage({
    source,
    quotes,
    words,
    focused,
    href,
}: {
    source: Source;
    quotes: string[] | undefined;
    words?: string[];
    focused: boolean;
    href: string;
}) {
    const { t } = useI18n();
    const ref = useRef<HTMLDivElement>(null);
    const long = source.text.length > CLAMP_CHARS;
    const [clamped, setClamped] = useState(long);
    const cited = quotes !== undefined;

    useEffect(() => {
        if (focused) ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }, [focused]);

    const heading = source.headings.at(-1);
    const where = [pages(source) && t("docs.pages", { pages: pages(source)! }), source.attachment].filter(Boolean).join(" · ");

    return (
        <div
            ref={ref}
            className={cn(
                "passage flex flex-col gap-1.5 rounded-lg border bg-background px-3 py-2.5",
                focused ? "border-focus bg-focus/5 ring-[3px] ring-focus" : cited ? "border-primary" : "border-border",
            )}
        >
            <div className="flex items-start gap-2 text-[12px]">
                <span className="font-mono text-muted-foreground">
                    <Handle handle={source.handle} />
                </span>
                <span className="min-w-0 flex-1 font-semibold">{heading}</span>
                {where && <span className="shrink-0 text-muted-foreground">{where}</span>}
                <Link
                    href={href}
                    title={t("viewer.showInDocument")}
                    aria-label={t("viewer.showInDocument")}
                    className="-my-0.5 shrink-0 rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-primary"
                >
                    <Maximize2 className="h-3.5 w-3.5" />
                </Link>
            </div>
            <div
                className={cn(
                    "document-text text-[14px] leading-relaxed [overflow-wrap:break-word]",
                    clamped && "max-h-36 overflow-hidden [mask-image:linear-gradient(to_bottom,black_70%,transparent)]",
                )}
            >
                <PassageMarkdown text={source.text} quotes={quotes ?? []} words={words} />
            </div>
            {long && (
                <button
                    type="button"
                    onClick={() => setClamped((v) => !v)}
                    className="self-start text-xs font-medium text-primary hover:underline"
                >
                    {clamped ? t("docs.showMore") : t("docs.showLess")}
                </button>
            )}
        </div>
    );
}

/** Every passage the model was shown for one answer, by document; the cited ones marked, their quotes highlighted.
 *  `onAsk`: a new inquiry about one of the documents (a document scope). */
export function DocumentsPanel({
    kb,
    answer,
    focus,
    onAsk,
}: {
    kb?: string;
    answer: Answer | null;
    focus: string | null;
    onAsk?: (doc: string) => void;
}) {
    const { t } = useI18n();
    const [tab, setTab] = useState<"all" | "cited">("all");
    const [collapsed, setCollapsed] = useState<Set<string>>(new Set());

    if (!answer) {
        return (
            <aside className="documents-panel hidden w-[400px] shrink-0 flex-col border-l border-border bg-card lg:flex">
                <div className="p-5 text-sm text-muted-foreground">{t("docs.none")}</div>
            </aside>
        );
    }

    const cited = citations(answer);
    const all = documents(answer);
    const shown = tab === "all" ? all : all.filter((d) => d.cited > 0);
    const focusDoc = focus ? answer.sources.find((s) => s.handle === focus)?.doc : undefined;

    const toggle = (doc: string) =>
        setCollapsed((prev) => {
            const next = new Set(prev);
            if (next.has(doc)) next.delete(doc);
            else next.add(doc);
            return next;
        });

    return (
        <aside className="documents-panel hidden w-[400px] shrink-0 flex-col border-l border-border bg-card lg:flex">
            <header className="flex flex-col gap-3 border-b border-border px-5 py-4">
                <h2 className="font-semibold">{t("docs.title")}</h2>
                <div className="flex w-fit gap-1 rounded-lg bg-muted p-1 text-[13px]">
                    {(["all", "cited"] as const).map((k) => (
                        <button
                            key={k}
                            type="button"
                            onClick={() => setTab(k)}
                            className={cn("rounded-md px-3 py-1", tab === k ? "bg-card font-medium shadow-sm" : "text-muted-foreground")}
                        >
                            {t(k === "all" ? "docs.all" : "docs.cited")} ·{" "}
                            {k === "all" ? all.length : all.filter((d) => d.cited > 0).length}
                        </button>
                    ))}
                </div>
            </header>
            <div className="flex flex-1 flex-col gap-3 overflow-y-auto p-4">
                {shown.map((d) => {
                    const first = d.passages[0];
                    const open = !collapsed.has(d.doc) || d.doc === focusDoc;
                    const old = first.superseded || first.invalid;
                    return (
                        <section key={d.doc} className={cn("rounded-xl border bg-card", d.cited ? "border-primary" : "border-border")}>
                            <div className="flex items-start">
                                <button
                                    type="button"
                                    onClick={() => toggle(d.doc)}
                                    className="flex min-w-0 flex-1 items-start gap-2 py-2.5 pl-3 text-left"
                                >
                                    {open ? (
                                        <ChevronDown className="mt-0.5 h-4 w-4 shrink-0" />
                                    ) : (
                                        <ChevronRight className="mt-0.5 h-4 w-4 shrink-0" />
                                    )}
                                    <span className="flex min-w-0 flex-1 flex-col gap-1">
                                        <span className="break-all text-[14px] font-medium">{fileName(d.doc)}</span>
                                        <span className="flex flex-wrap items-center gap-1.5 text-[12px] text-muted-foreground">
                                            {first.doc_id && <span>{first.doc_id}</span>}
                                            {first.revision && <span>{t("docs.revision", { revision: first.revision })}</span>}
                                            <span>
                                                {d.passages.length === 1
                                                    ? t("docs.passage")
                                                    : t("docs.passages", { count: d.passages.length })}
                                            </span>
                                            {d.cited > 0 && (
                                                <span className="font-medium text-primary">
                                                    · {t("docs.cited")} {d.cited}
                                                </span>
                                            )}
                                            {old && (
                                                <span className="rounded-full bg-warning-background px-2 font-medium text-warning">
                                                    {t(first.invalid ? "docs.invalid" : "docs.superseded")}
                                                </span>
                                            )}
                                        </span>
                                        {alsoIn(d.passages).length > 0 && (
                                            <span className="text-[12px] text-muted-foreground">
                                                {t("docs.alsoIn", { documents: alsoIn(d.passages).join(", ") })}
                                            </span>
                                        )}
                                    </span>
                                </button>
                                {onAsk && !d.doc.startsWith("entity:") && (
                                    <button
                                        type="button"
                                        onClick={() => onAsk(d.doc)}
                                        title={t("scope.askOne")}
                                        aria-label={t("scope.askOne")}
                                        className="my-1.5 shrink-0 rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-primary"
                                    >
                                        <MessageSquarePlus className="h-4 w-4" />
                                    </button>
                                )}
                                {dmsUrl(first) && (
                                    <a
                                        href={dmsUrl(first)!}
                                        {...dmsLinkTarget(dmsUrl(first)!)}
                                        title={t("docs.openInDms")}
                                        aria-label={t("docs.openInDms")}
                                        className="my-1.5 shrink-0 rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-primary"
                                    >
                                        <ExternalLink className="h-4 w-4" />
                                    </a>
                                )}
                                <Link
                                    href={viewerHref(answer.answer_id, d.doc, undefined, kb)}
                                    title={d.doc.startsWith("entity:") ? t("entity.openTimeline") : t("viewer.open")}
                                    aria-label={d.doc.startsWith("entity:") ? t("entity.openTimeline") : t("viewer.open")}
                                    className="m-1.5 shrink-0 rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-primary"
                                >
                                    <Maximize2 className="h-4 w-4" />
                                </Link>
                            </div>
                            {open && (
                                <div className="flex flex-col gap-2 px-3 pb-3">
                                    {d.passages.map((s) => (
                                        <Passage
                                            key={s.handle}
                                            source={s}
                                            quotes={cited.get(s.handle)}
                                            focused={s.handle === focus}
                                            href={viewerHref(answer.answer_id, d.doc, s.handle, kb)}
                                        />
                                    ))}
                                </div>
                            )}
                        </section>
                    );
                })}
            </div>
        </aside>
    );
}

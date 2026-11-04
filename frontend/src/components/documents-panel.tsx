"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { Answer, Source } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { citations, documents, fileName, marked, pages } from "@/lib/sources";

/** Shown whole up to this length; longer passages start clamped. */
const CLAMP_CHARS = 420;

function Passage({ source, quotes, focused }: { source: Source; quotes: string[] | undefined; focused: boolean }) {
    const { t } = useI18n();
    const ref = useRef<HTMLDivElement>(null);
    const long = source.text.length > CLAMP_CHARS;
    const [clamped, setClamped] = useState(long && !focused);
    const cited = quotes !== undefined;

    useEffect(() => {
        if (focused) {
            setClamped(false);
            ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
        }
    }, [focused]);

    const heading = source.headings.at(-1);
    const where = [pages(source) && t("docs.pages", { pages: pages(source)! }), source.attachment].filter(Boolean).join(" · ");

    return (
        <div
            ref={ref}
            className={cn(
                "flex flex-col gap-1.5 rounded-lg border bg-background px-3 py-2.5",
                cited ? "border-primary" : "border-border",
                focused && "ring-2 ring-primary/40",
            )}
        >
            <div className="flex items-start gap-2 text-[12px]">
                <span className="font-mono text-muted-foreground">{source.handle}</span>
                <span className="min-w-0 flex-1 font-semibold">{heading}</span>
                {where && <span className="shrink-0 text-muted-foreground">{where}</span>}
            </div>
            <div className={cn("whitespace-pre-wrap text-[13px] leading-relaxed", clamped && "line-clamp-6")}>
                {marked(source.text, quotes ?? []).map((part, i) =>
                    part.quote ? (
                        <mark key={i} className="rounded-sm bg-mark text-inherit">
                            {part.text}
                        </mark>
                    ) : (
                        <span key={i}>{part.text}</span>
                    ),
                )}
            </div>
            {long && (
                <button type="button" onClick={() => setClamped((v) => !v)} className="self-start text-xs font-medium text-primary hover:underline">
                    {clamped ? t("docs.showMore") : t("docs.showLess")}
                </button>
            )}
        </div>
    );
}

/** Every passage the model was shown for one answer, by document; the cited ones marked, their quotes highlighted. */
export function DocumentsPanel({ answer, focus }: { answer: Answer | null; focus: string | null }) {
    const { t } = useI18n();
    const [tab, setTab] = useState<"all" | "cited">("all");
    const [collapsed, setCollapsed] = useState<Set<string>>(new Set());

    if (!answer) {
        return (
            <aside className="hidden w-[400px] shrink-0 flex-col border-l border-border bg-card lg:flex">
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
        <aside className="hidden w-[400px] shrink-0 flex-col border-l border-border bg-card lg:flex">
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
                            {t(k === "all" ? "docs.all" : "docs.cited")} · {k === "all" ? all.length : all.filter((d) => d.cited > 0).length}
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
                            <button type="button" onClick={() => toggle(d.doc)} className="flex w-full items-start gap-2 px-3 py-2.5 text-left">
                                {open ? <ChevronDown className="mt-0.5 h-4 w-4 shrink-0" /> : <ChevronRight className="mt-0.5 h-4 w-4 shrink-0" />}
                                <span className="flex min-w-0 flex-1 flex-col gap-1">
                                    <span className="break-all text-[14px] font-medium">{fileName(d.doc)}</span>
                                    <span className="flex flex-wrap items-center gap-1.5 text-[12px] text-muted-foreground">
                                        {first.doc_id && <span>{first.doc_id}</span>}
                                        {first.revision && <span>{t("docs.revision", { revision: first.revision })}</span>}
                                        <span>{d.passages.length === 1 ? t("docs.passage") : t("docs.passages", { count: d.passages.length })}</span>
                                        {d.cited > 0 && <span className="font-medium text-primary">· {t("docs.cited")} {d.cited}</span>}
                                        {old && (
                                            <span className="rounded-full bg-warning-background px-2 font-medium text-warning">
                                                {t(first.invalid ? "docs.invalid" : "docs.superseded")}
                                            </span>
                                        )}
                                    </span>
                                </span>
                            </button>
                            {open && (
                                <div className="flex flex-col gap-2 px-3 pb-3">
                                    {d.passages.map((s) => (
                                        <Passage key={s.handle} source={s} quotes={cited.get(s.handle)} focused={s.handle === focus} />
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

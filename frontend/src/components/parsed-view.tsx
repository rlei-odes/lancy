"use client";

import { RefObject, useEffect, useMemo, useRef } from "react";
import { ParsedBlock, ParsedCell, ParsedPart } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { cut, findSpans, Span } from "@/lib/text-marks";

/** A passage in the parsed document: its part ("" for the file itself, else the attachment's name), its items and the quotes cited from it. */
export type ParsedRegion = { id: string; part: string; refs: string[]; quotes: string[] };

const blockKey = (part: string, ref: string) => `${part}|${ref}`;
// A text unit: a block's text (cell -1) or one table cell (by its index among the table's cells).
const unitKey = (block: string, cell: number) => `${block}#${cell}`;

const INDENT = ["", "ml-6", "ml-12", "ml-16"];
const HEADING = ["", "text-xl", "text-lg", "text-base", "text-[15px]", "text-sm", "text-sm"];

function Marked({ text, spans }: { text: string; spans: Span[] | undefined }) {
    if (!spans?.length) return <>{text}</>;
    return (
        <>
            {cut(text, spans).map((p, i) =>
                p.mark ? (
                    <mark key={i} className="rounded-sm bg-mark text-inherit">
                        {p.text}
                    </mark>
                ) : (
                    p.text
                ),
            )}
        </>
    );
}

function Table({ rows, marks, keyOf }: { rows: ParsedCell[][]; marks: Map<string, Span[]>; keyOf: (cell: number) => string }) {
    let n = 0;
    return (
        <div className="overflow-x-auto">
            <table className="w-full border-collapse text-[13px]">
                <tbody>
                    {rows.map((row, r) => (
                        <tr key={r}>
                            {row.map((c) => {
                                const k = keyOf(n++);
                                const Cell = c.header ? "th" : "td";
                                return (
                                    <Cell
                                        key={k}
                                        rowSpan={c.rowspan}
                                        colSpan={c.colspan}
                                        className={cn(
                                            "border border-border px-2 py-1 text-left align-top",
                                            c.header && "bg-muted font-semibold",
                                        )}
                                    >
                                        <Marked text={c.text} spans={marks.get(k)} />
                                    </Cell>
                                );
                            })}
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    );
}

function Block({ block, part, marks }: { block: ParsedBlock; part: string; marks: Map<string, Span[]> }) {
    const { t } = useI18n();
    const key = blockKey(part, block.ref);
    switch (block.kind) {
        case "heading":
            return (
                <div className={cn("font-semibold", HEADING[block.level])}>
                    <Marked text={block.text} spans={marks.get(unitKey(key, -1))} />
                </div>
            );
        case "sheet":
            return (
                <div className="w-fit rounded-md bg-muted px-2 py-0.5 text-[12px] font-medium">
                    {t("viewer.sheet", { name: block.text })}
                </div>
            );
        case "list_item":
            return (
                <div className={cn("flex gap-2", INDENT[Math.min(block.depth, 3)])}>
                    <span className="shrink-0 text-muted-foreground">{block.marker}</span>
                    <span>
                        <Marked text={block.text} spans={marks.get(unitKey(key, -1))} />
                    </span>
                </div>
            );
        case "table":
            return <Table rows={block.rows} marks={marks} keyOf={(cell) => unitKey(key, cell)} />;
        case "picture":
            return <div className="text-[13px] italic text-muted-foreground">{t("viewer.picture", { caption: block.text || "–" })}</div>;
        default:
            return (
                <div className="whitespace-pre-line">
                    <Marked text={block.text} spans={marks.get(unitKey(key, -1))} />
                </div>
            );
    }
}

/** A document as Docling parsed it: blocks in reading order, the passages' items framed (the active one stronger), their quotes marked. */
export function ParsedView({
    parts,
    regions,
    active,
    scroller,
    onLocated,
}: {
    parts: ParsedPart[];
    regions: ParsedRegion[];
    active: string | null;
    scroller: RefObject<HTMLDivElement | null>;
    onLocated: (ids: Set<string>) => void;
}) {
    const { t } = useI18n();
    const elements = useRef(new Map<string, HTMLDivElement>());

    // Which region each block belongs to, and the quotes' places, matched over the region's text units in order.
    const { owner, marks, found } = useMemo(() => {
        const owner = new Map<string, string[]>();
        const marks = new Map<string, Span[]>();
        const found = new Set<string>();
        for (const r of regions) {
            const part = parts.find((p) => (p.attachment ?? "") === r.part);
            if (!part) continue;
            const refs = new Set(r.refs);
            const units: string[] = [];
            const keys: string[] = [];
            for (const b of part.blocks) {
                if (!b.refs.some((x) => refs.has(x))) continue;
                const key = blockKey(r.part, b.ref);
                owner.set(key, [...(owner.get(key) ?? []), r.id]);
                if (b.kind === "table")
                    b.rows.flat().forEach((c, i) => {
                        units.push(c.text);
                        keys.push(unitKey(key, i));
                    });
                else {
                    units.push(b.text);
                    keys.push(unitKey(key, -1));
                }
            }
            for (const q of r.quotes) {
                const spans = findSpans(q, units);
                if (!spans) continue;
                found.add(r.id);
                for (const [u, s] of spans) marks.set(keys[u], [...(marks.get(keys[u]) ?? []), ...s]);
            }
        }
        return { owner, marks, found };
    }, [parts, regions]);

    useEffect(() => onLocated(found), [found, onLocated]);

    // Scroll to the active passage: its first marked block, else its first block.
    useEffect(() => {
        const r = regions.find((x) => x.id === active);
        const box = scroller.current;
        if (!r || !box) return;
        const part = parts.find((p) => (p.attachment ?? "") === r.part);
        const keys = (part?.blocks ?? []).map((b) => blockKey(r.part, b.ref)).filter((k) => owner.get(k)?.includes(r.id));
        const target = keys.find((k) => [...marks.keys()].some((m) => m.startsWith(`${k}#`))) ?? keys[0];
        const el = target && elements.current.get(target);
        if (!el) return;
        box.scrollTo({ top: el.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop - 96, behavior: "smooth" });
    }, [active, regions, parts, owner, marks, scroller]);

    return (
        <div className="mx-auto flex w-full max-w-[880px] flex-col gap-6">
            {parts.map((p) => {
                const part = p.attachment ?? "";
                return (
                    <section
                        key={part}
                        className="document-text flex flex-col gap-2 rounded-xl border border-border bg-card px-6 py-5 text-[15px] leading-relaxed"
                    >
                        {p.attachment && (
                            <div className="mb-2 text-[12px] font-medium text-muted-foreground">
                                {t("viewer.attachmentPart", { name: p.attachment })}
                            </div>
                        )}
                        {p.blocks.map((b) => {
                            const key = blockKey(part, b.ref);
                            const regionsHere = owner.get(key) ?? [];
                            return (
                                <div
                                    key={key}
                                    ref={(el) => {
                                        if (el) elements.current.set(key, el);
                                        else elements.current.delete(key);
                                    }}
                                    className={cn(
                                        "-mx-3 rounded-md border-l-2 px-3 py-0.5",
                                        active && regionsHere.includes(active)
                                            ? "border-primary bg-primary/5"
                                            : regionsHere.length
                                              ? "border-primary/30"
                                              : "border-transparent",
                                    )}
                                >
                                    <Block block={b} part={part} marks={marks} />
                                </div>
                            );
                        })}
                    </section>
                );
            })}
        </div>
    );
}

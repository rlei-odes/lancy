"use client";

import { RefObject, useEffect, useRef, useState } from "react";
import type { PDFDocumentLoadingTask, PDFDocumentProxy } from "pdfjs-dist";
import { locate, overlap, PageText, Rect, TextRun } from "@/lib/pdf-text";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { LoadingState } from "@/components/loading-state";

/** A passage on the pages: the chunk's boxes and the quotes cited from it. */
export type Region = { id: string; pageStart: number | null; boxes: { page: number; box: Rect }[]; quotes: string[] };

type Size = { width: number; height: number };

/** Rendered at most this wide (CSS pixels, times the device pixel ratio); the canvas scales down to the column. */
const MAX_WIDTH = 1100;

async function loadPdf(url: string): Promise<PDFDocumentLoadingTask> {
    const pdfjs = await import("pdfjs-dist");
    pdfjs.GlobalWorkerOptions.workerSrc = new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url).toString();
    return pdfjs.getDocument({ url, withCredentials: true });
}

function Page({
    pdf,
    n,
    size,
    visible,
    boxes,
    marks,
    pageRef,
}: {
    pdf: PDFDocumentProxy;
    n: number;
    size: Size;
    visible: boolean;
    boxes: { box: Rect; active: boolean }[];
    marks: { rect: Rect; active: boolean }[];
    pageRef: (el: HTMLDivElement | null) => void;
}) {
    const canvas = useRef<HTMLCanvasElement>(null);
    const text = useRef<HTMLDivElement>(null);
    const root = useRef<HTMLDivElement | null>(null);
    const [drawn, setDrawn] = useState(false);

    // The text layer is laid out in PDF points times --total-scale-factor: CSS pixels per point at the page's
    // current width. A CSS variable set on the element, since the width follows the column.
    useEffect(() => {
        const el = root.current;
        if (!el) return;
        const observer = new ResizeObserver(() => el.style.setProperty("--total-scale-factor", String(el.clientWidth / size.width)));
        observer.observe(el);
        return () => observer.disconnect();
    }, [size.width]);

    useEffect(() => {
        if (!visible || drawn || !canvas.current) return;
        let cancelled = false;
        (async () => {
            const page = await pdf.getPage(n);
            const width = Math.min(canvas.current!.parentElement!.clientWidth, MAX_WIDTH) * window.devicePixelRatio;
            const viewport = page.getViewport({ scale: width / size.width });
            if (cancelled || !canvas.current) return;
            canvas.current.width = viewport.width;
            canvas.current.height = viewport.height;
            await page.render({ canvas: canvas.current, viewport }).promise;
            if (cancelled || !text.current) return;
            // Selectable text over the canvas.
            const { TextLayer } = await import("pdfjs-dist");
            text.current.replaceChildren();
            await new TextLayer({
                textContentSource: page.streamTextContent(),
                container: text.current,
                viewport: page.getViewport({ scale: 1 }),
            }).render();
            if (!cancelled) setDrawn(true);
        })();
        return () => {
            cancelled = true;
        };
    }, [pdf, n, size, visible, drawn]);

    return (
        <div
            ref={(el) => {
                root.current = el;
                pageRef(el);
            }}
            data-page={n}
            className="relative bg-white shadow-sm ring-1 ring-border [--scale-round-x:1px] [--scale-round-y:1px]"
        >
            {/* Width and height attributes give the placeholder the page's shape until it is drawn. */}
            <canvas ref={canvas} width={size.width} height={size.height} className="block h-auto w-full" />
            <svg viewBox="0 0 1 1" preserveAspectRatio="none" className="pointer-events-none absolute inset-0 h-full w-full" aria-hidden>
                {boxes.map((b, i) => (
                    <rect
                        key={`b${i}`}
                        x={b.box[0] - 0.004}
                        y={b.box[1] - 0.003}
                        width={b.box[2] - b.box[0] + 0.008}
                        height={b.box[3] - b.box[1] + 0.006}
                        rx={0.004}
                        vectorEffect="non-scaling-stroke"
                        strokeWidth={b.active ? 2 : 1}
                        className={b.active ? "fill-primary/5 stroke-primary" : "fill-transparent stroke-primary/25"}
                    />
                ))}
                {/* The page stays white in dark mode, so the mark keeps one colour. */}
                {marks.map((m, i) => (
                    <rect
                        key={`m${i}`}
                        x={m.rect[0]}
                        y={m.rect[1]}
                        width={m.rect[2] - m.rect[0]}
                        height={m.rect[3] - m.rect[1]}
                        className={cn("mix-blend-multiply", m.active ? "fill-yellow-300" : "fill-yellow-100")}
                    />
                ))}
            </svg>
            <div ref={text} className="textLayer" />
        </div>
    );
}

/** A PDF as continuous pages, drawn as they come into view; the regions' boxes outlined, their quotes marked, the active one scrolled to. */
export function PdfPages({
    url,
    regions,
    active,
    scroller,
    onFailed,
    onLocated,
}: {
    url: string;
    regions: Region[];
    active: string | null;
    scroller: RefObject<HTMLDivElement | null>;
    onFailed: (message: string) => void;
    /** The regions whose quotes were found on the pages. */
    onLocated: (ids: Set<string>) => void;
}) {
    const { t } = useI18n();
    const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null);
    const [sizes, setSizes] = useState<Size[]>([]);
    const [visible, setVisible] = useState<Set<number>>(new Set());
    const [marks, setMarks] = useState<Map<string, Map<number, Rect[]>>>(new Map());
    const pages = useRef(new Map<number, HTMLDivElement>());
    const texts = useRef(new Map<number, Promise<PageText>>());

    useEffect(() => {
        let task: PDFDocumentLoadingTask | null = null;
        let cancelled = false;
        loadPdf(url)
            .then(async (loading) => {
                task = loading;
                const d = await loading.promise;
                const s: Size[] = [];
                for (let n = 1; n <= d.numPages; n++) {
                    const v = (await d.getPage(n)).getViewport({ scale: 1 });
                    s.push({ width: v.width, height: v.height });
                }
                if (cancelled) return;
                setSizes(s);
                setPdf(d);
            })
            .catch((e) => onFailed(e instanceof Error ? e.message : String(e)));
        return () => {
            cancelled = true;
            (task as PDFDocumentLoadingTask | null)?.destroy();
        };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [url]);

    // Pages are drawn when they come near the view.
    useEffect(() => {
        if (!pdf) return;
        const observer = new IntersectionObserver(
            (entries) => {
                const shown = entries.filter((e) => e.isIntersecting).map((e) => Number((e.target as HTMLElement).dataset.page));
                if (shown.length) setVisible((prev) => new Set([...prev, ...shown]));
            },
            { root: scroller.current, rootMargin: "1200px 0px" },
        );
        pages.current.forEach((el) => observer.observe(el));
        return () => observer.disconnect();
    }, [pdf, sizes, scroller]);

    // The quotes' places: searched on the chunk's pages and the next, the occurrence inside the chunk's boxes preferred.
    useEffect(() => {
        if (!pdf) return;
        let cancelled = false;
        const text = (n: number) => {
            if (!texts.current.has(n))
                texts.current.set(
                    n,
                    pdf.getPage(n).then(async (page) => {
                        const viewport = page.getViewport({ scale: 1 });
                        const content = await page.getTextContent();
                        const runs = content.items.filter((i): i is TextRun & (typeof content.items)[number] => "str" in i) as TextRun[];
                        return {
                            page: n,
                            runs,
                            toPage: (x: number, y: number) => {
                                const [vx, vy] = viewport.convertToViewportPoint(x, y);
                                return [vx / viewport.width, vy / viewport.height] as [number, number];
                            },
                        };
                    }),
                );
            return texts.current.get(n)!;
        };
        (async () => {
            const found = new Map<string, Map<number, Rect[]>>();
            for (const r of regions) {
                if (!r.quotes.length) continue;
                const onPages = [...new Set(r.boxes.map((b) => b.page))];
                const first = onPages.length ? Math.min(...onPages) : r.pageStart;
                if (first == null) continue;
                const last = Math.min(pdf.numPages, (onPages.length ? Math.max(...onPages) : first) + 1);
                const pageTexts = await Promise.all(Array.from({ length: last - first + 1 }, (_, i) => text(first + i)));
                const all = new Map<number, Rect[]>();
                for (const q of r.quotes) {
                    const matches = locate(q, pageTexts);
                    if (!matches.length) continue;
                    const best = matches.reduce((a, b) => (overlap(b, r.boxes) > overlap(a, r.boxes) ? b : a));
                    for (const [p, rs] of best) all.set(p, [...(all.get(p) ?? []), ...rs]);
                }
                found.set(r.id, all);
            }
            if (cancelled) return;
            setMarks(found);
            onLocated(new Set([...found].filter(([, m]) => m.size > 0).map(([id]) => id)));
        })().catch((e) => onFailed(e instanceof Error ? e.message : String(e)));
        return () => {
            cancelled = true;
        };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [pdf, regions]);

    // Scroll to the active passage: its first quote mark, else its first box, else its first page.
    useEffect(() => {
        const r = regions.find((x) => x.id === active);
        if (!pdf || !r || !scroller.current) return;
        const m = marks.get(r.id);
        const firstMark = m && m.size ? [...m.entries()].sort((a, b) => a[0] - b[0])[0] : null;
        const target: [number, number] | null = firstMark
            ? [firstMark[0], Math.min(...firstMark[1].map((x) => x[1]))]
            : r.boxes.length
              ? [r.boxes[0].page, r.boxes[0].box[1]]
              : r.pageStart != null
                ? [r.pageStart, 0]
                : null;
        if (!target) return;
        const el = pages.current.get(target[0]);
        if (!el) return;
        scroller.current.scrollTo({ top: el.offsetTop + target[1] * el.clientHeight - 120, behavior: "smooth" });
    }, [pdf, active, marks, regions, scroller]);

    if (!pdf) return <LoadingState text={t("viewer.loading")} className="p-6" />;

    return (
        <div className="mx-auto flex w-full max-w-[1100px] flex-col gap-4">
            {sizes.map((size, i) => {
                const n = i + 1;
                const boxes = regions.flatMap((r) =>
                    r.boxes.filter((b) => b.page === n).map((b) => ({ box: b.box, active: r.id === active })),
                );
                const pageMarks = regions.flatMap((r) =>
                    (marks.get(r.id)?.get(n) ?? []).map((rect) => ({ rect, active: r.id === active })),
                );
                // The active passage's marks drawn last, over the others.
                pageMarks.sort((a, b) => Number(a.active) - Number(b.active));
                return (
                    <div key={n} className="flex flex-col gap-1">
                        <Page
                            pdf={pdf}
                            n={n}
                            size={size}
                            visible={visible.has(n)}
                            boxes={boxes}
                            marks={pageMarks}
                            pageRef={(el) => {
                                if (el) pages.current.set(n, el);
                                else pages.current.delete(n);
                            }}
                        />
                        <span className="self-center text-[11px] text-muted-foreground">
                            {t("viewer.page", { page: n, pages: sizes.length })}
                        </span>
                    </div>
                );
            })}
        </div>
    );
}

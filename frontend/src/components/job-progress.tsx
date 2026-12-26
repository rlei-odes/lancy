"use client";

import { QueueJob } from "@/lib/api";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";

/** An intake job's progress, as the queue page and the event log show it. */

export const seconds = (from: string, to: string) => (new Date(to).getTime() - new Date(from).getTime()) / 1000;

export const duration = (s: number) =>
    s < 60
        ? `${Math.max(0, Math.round(s))} s`
        : s < 3600
          ? `${Math.floor(s / 60)} min ${Math.floor(s % 60)} s`
          : `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;

/** A bar of counts side by side, each as wide as its share of `total` (their sum unless given). */
export function SegmentBar({ parts, total }: { parts: { count: number; tone: string }[]; total?: number }) {
    const all = total ?? parts.reduce((n, p) => n + p.count, 0);
    return (
        <div aria-hidden className="flex h-2 w-full gap-0.5 overflow-hidden rounded-full bg-muted">
            {parts.map(
                (p) =>
                    p.count > 0 && (
                        <svg
                            key={p.tone}
                            viewBox="0 0 1 1"
                            preserveAspectRatio="none"
                            className={cn("h-full", p.tone)}
                            width={`${(p.count / all) * 100}%`}
                        >
                            <rect width={1} height={1} className="fill-transparent" />
                        </svg>
                    ),
            )}
        </div>
    );
}

/** What a running job is at: its step, and the pages read while a PDF is parsed. */
export function JobStep({ job }: { job: QueueJob }) {
    const { t } = useI18n();
    return (
        <>
            {job.pages_done !== null && job.pages_total !== null
                ? t("queue.step.pages", { done: job.pages_done, total: job.pages_total })
                : t(`queue.step.${job.step ?? "starting"}` as Key)}
        </>
    );
}

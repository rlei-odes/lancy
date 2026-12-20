"use client";

import { useCallback, useEffect, useState } from "react";
import { api, Queue, QueueJob } from "@/lib/api";
import { formatDateTime } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Button, Card, errorText, Notice, PageTitle } from "@/components/admin-ui";
import { Select } from "@/components/select";

/** How often the page asks for the queue again. */
const REFRESH_MS = 3000;
/** The worker polls every 2 s while idle: idle and silent for longer than this, it is not running. */
const SILENT_S = 30;

type Finished = "" | "done" | "failed" | "cancelled";

const seconds = (from: string, to: string) => (new Date(to).getTime() - new Date(from).getTime()) / 1000;

const duration = (s: number) =>
    s < 60
        ? `${Math.max(0, Math.round(s))} s`
        : s < 3600
          ? `${Math.floor(s / 60)} min ${Math.floor(s % 60)} s`
          : `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;

const chip = "rounded px-1.5 py-0.5 text-[12px] font-medium";
const stateChip: Record<QueueJob["state"], string> = {
    queued: "bg-muted text-muted-foreground",
    running: "bg-primary/10 text-primary",
    done: "bg-primary/10 text-primary",
    failed: "bg-destructive/10 text-destructive",
    cancelled: "bg-muted text-muted-foreground",
};

/** A job's document: its title (or file name), and below it the DMS ID, revision/version and KB. */
function Doc({ job }: { job: QueueJob }) {
    const { t } = useI18n();
    return (
        <div className="min-w-0">
            <div className="truncate" title={job.filename ?? undefined}>
                {job.title || job.filename || job.doc_id}
                {job.reason === "reindex" && <span className={cn(chip, "ml-2 bg-muted text-muted-foreground")}>{t("queue.reindex")}</span>}
            </div>
            <div className="truncate font-mono text-[11px] text-muted-foreground">
                {job.kb} · {job.doc_id} {job.revision}/{job.version}
            </div>
        </div>
    );
}

/** The intake queue: whether the ingest worker is alive and what it does, what waits in which order, how the last
 *  day went, and the jobs finished lately with their errors. Refreshes on its own; queued and running jobs can be
 *  cancelled. */
export default function QueuePage() {
    const { t } = useI18n();
    const [queue, setQueue] = useState<Queue | null>(null);
    const [finished, setFinished] = useState<Finished>("");
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
    const [cancelling, setCancelling] = useState<string | null>(null);

    const load = useCallback(
        () =>
            api
                .queue(finished)
                .then((q) => {
                    setQueue(q);
                    setNotice((n) => (n?.ok === false ? null : n));
                })
                .catch((e) => setNotice({ ok: false, text: errorText(e) })),
        [finished],
    );
    useEffect(() => {
        load();
        const timer = setInterval(() => {
            if (!document.hidden) load();
        }, REFRESH_MS);
        return () => clearInterval(timer);
    }, [load]);

    const cancel = async (job: QueueJob) => {
        if (!window.confirm(t("queue.cancelConfirm", { doc: job.title || job.filename || job.doc_id }))) return;
        setCancelling(job.id);
        try {
            const j = await api.cancelJob(job.id);
            setNotice({ ok: true, text: t(j.state === "cancelled" ? "queue.cancelled" : "queue.cancelRequested") });
            await load();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setCancelling(null);
    };

    if (!queue) return <Notice notice={notice} />;
    const { now, running, next, last_day: day } = queue;
    const silent = queue.worker_contact === null ? null : seconds(queue.worker_contact, now);
    const eta = day.median_run_seconds === null ? null : queue.queued.total * day.median_run_seconds;

    const cancelButton = (job: QueueJob) => (
        <Button
            variant="secondary"
            className="px-2.5 py-1 text-[13px]"
            busy={cancelling === job.id}
            disabled={job.cancel_requested}
            onClick={() => cancel(job)}
        >
            {job.cancel_requested ? t("queue.cancelling") : t("queue.cancel")}
        </Button>
    );

    const worker =
        running.length > 0
            ? { ok: true, text: t("queue.workerBusy") }
            : silent === null
              ? { ok: queue.queued.total === 0, text: t("queue.workerUnseen") }
              : silent > SILENT_S
                ? { ok: false, text: t("queue.workerSilent", { time: duration(silent) }) }
                : { ok: true, text: t("queue.workerIdle") };

    return (
        <>
            <PageTitle title={t("queue.title")} hint={t("queue.hint")} />
            <Card>
                <div className="flex items-center gap-2">
                    <span aria-hidden className={cn("h-2.5 w-2.5 shrink-0 rounded-full", worker.ok ? "bg-primary" : "bg-warning")} />
                    <h2 className="font-semibold">{t("queue.worker")}</h2>
                    <span className={cn("text-sm", worker.ok ? "text-muted-foreground" : "text-warning")}>{worker.text}</span>
                </div>
                <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-[auto_1fr_auto_1fr]">
                    <dt className="text-muted-foreground">{t("queue.queued")}</dt>
                    <dd className="tabular-nums">
                        {queue.queued.total}
                        {queue.queued.reindexes > 0 && (
                            <span className="text-muted-foreground">
                                {" "}
                                ({t("queue.split", { pushes: queue.queued.pushes, reindexes: queue.queued.reindexes })})
                            </span>
                        )}
                    </dd>
                    <dt className="text-muted-foreground">{t("queue.eta")}</dt>
                    <dd className="tabular-nums">{eta === null || eta === 0 ? "—" : `≈ ${duration(eta)}`}</dd>
                    <dt className="text-muted-foreground">{t("queue.doneLastHour")}</dt>
                    <dd className="tabular-nums">{day.done_last_hour}</dd>
                    <dt className="text-muted-foreground">{t("queue.lastDay")}</dt>
                    <dd className="tabular-nums">
                        {t("queue.outcomes", { done: day.done, failed: day.failed, cancelled: day.cancelled })}
                    </dd>
                    <dt className="text-muted-foreground">{t("queue.medianRun")}</dt>
                    <dd className="tabular-nums">{day.median_run_seconds === null ? "—" : duration(day.median_run_seconds)}</dd>
                    <dt className="text-muted-foreground">{t("queue.medianWait")}</dt>
                    <dd className="tabular-nums">{day.median_wait_seconds === null ? "—" : duration(day.median_wait_seconds)}</dd>
                </dl>
                <p className="text-[12px] text-muted-foreground">{t("queue.statsHint")}</p>
            </Card>

            <Card>
                <h2 className="font-semibold">{t("queue.running")}</h2>
                {running.length === 0 ? (
                    <p className="text-sm text-muted-foreground">{t("queue.noneRunning")}</p>
                ) : (
                    <table className="w-full table-fixed text-sm">
                        <thead className="text-left text-[12px] text-muted-foreground">
                            <tr>
                                <th className="py-1 font-medium">{t("queue.document")}</th>
                                <th className="w-44 py-1 font-medium">{t("queue.step")}</th>
                                <th className="w-24 py-1 text-right font-medium">{t("queue.runningFor")}</th>
                                <th className="w-32 py-1" />
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-border">
                            {running.map((job) => (
                                <tr key={job.id}>
                                    <td className="py-1.5 pr-3">
                                        <Doc job={job} />
                                    </td>
                                    <td className="py-1.5">{t(`queue.step.${job.step ?? "starting"}` as Key)}</td>
                                    <td className="py-1.5 text-right tabular-nums">
                                        {job.started_at && duration(seconds(job.started_at, now))}
                                    </td>
                                    <td className="py-1.5 text-right">{cancelButton(job)}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                )}
            </Card>

            <Card>
                <div>
                    <h2 className="font-semibold">{t("queue.next")}</h2>
                    <p className="mt-1 text-[13px] text-muted-foreground">{t("queue.nextHint")}</p>
                </div>
                {next.length === 0 ? (
                    <p className="text-sm text-muted-foreground">{t("queue.empty")}</p>
                ) : (
                    <>
                        <table className="w-full table-fixed text-sm">
                            <thead className="text-left text-[12px] text-muted-foreground">
                                <tr>
                                    <th className="w-10 py-1 font-medium">#</th>
                                    <th className="py-1 font-medium">{t("queue.document")}</th>
                                    <th className="w-24 py-1 text-right font-medium">{t("queue.waiting")}</th>
                                    <th className="w-32 py-1" />
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-border">
                                {next.map((job, i) => (
                                    <tr key={job.id}>
                                        <td className="py-1.5 tabular-nums text-muted-foreground">{i + 1}</td>
                                        <td className="py-1.5 pr-3">
                                            <Doc job={job} />
                                        </td>
                                        <td className="py-1.5 text-right tabular-nums" title={formatDateTime(job.created_at)}>
                                            {duration(seconds(job.created_at, now))}
                                        </td>
                                        <td className="py-1.5 text-right">{cancelButton(job)}</td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                        {queue.queued.total > next.length && (
                            <p className="text-sm text-muted-foreground">{t("queue.more", { count: queue.queued.total - next.length })}</p>
                        )}
                    </>
                )}
            </Card>

            <Card>
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <h2 className="font-semibold">{t("queue.finished")}</h2>
                    <Select
                        label={t("queue.finished")}
                        value={finished}
                        onChange={(v) => setFinished(v as Finished)}
                        options={[
                            { value: "", label: t("queue.all") },
                            { value: "done", label: t("queue.state.done") },
                            { value: "failed", label: t("queue.state.failed") },
                            { value: "cancelled", label: t("queue.state.cancelled") },
                        ]}
                    />
                </div>
                {queue.finished.length === 0 ? (
                    <p className="text-sm text-muted-foreground">{t("queue.noneFinished")}</p>
                ) : (
                    <table className="w-full table-fixed text-sm">
                        <thead className="text-left text-[12px] text-muted-foreground">
                            <tr>
                                <th className="py-1 font-medium">{t("queue.document")}</th>
                                <th className="w-28 py-1 font-medium">{t("queue.outcome")}</th>
                                <th className="w-24 py-1 text-right font-medium">{t("queue.ran")}</th>
                                <th className="w-44 py-1 text-right font-medium">{t("queue.finishedAt")}</th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-border">
                            {queue.finished.map((job) => (
                                <tr key={job.id} className="align-top">
                                    <td className="py-1.5 pr-3">
                                        <Doc job={job} />
                                        {job.error && job.state !== "cancelled" && (
                                            <div className="mt-1 whitespace-pre-wrap break-words text-[12px] text-destructive">
                                                {job.error}
                                            </div>
                                        )}
                                    </td>
                                    <td className="py-1.5">
                                        <span className={cn(chip, stateChip[job.state])}>{t(`queue.state.${job.state}` as Key)}</span>
                                    </td>
                                    <td className="py-1.5 text-right tabular-nums">
                                        {job.started_at && job.finished_at ? duration(seconds(job.started_at, job.finished_at)) : "—"}
                                    </td>
                                    <td className="py-1.5 text-right tabular-nums">{job.finished_at && formatDateTime(job.finished_at)}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                )}
            </Card>
            <Notice notice={notice} />
        </>
    );
}

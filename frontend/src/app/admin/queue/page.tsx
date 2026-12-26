"use client";

import { ReactNode, useCallback, useEffect, useState } from "react";
import { ChevronRight, OctagonX, Play } from "lucide-react";
import { api, Queue, QueueJob } from "@/lib/api";
import { formatDateTime } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Button, Card, errorText, Notice, PageTitle } from "@/components/admin-ui";
import { duration, JobStep, seconds, SegmentBar } from "@/components/job-progress";
import { Select } from "@/components/select";

/** How often the page asks for the queue again. */
const REFRESH_MS = 3000;
/** The worker polls every 2 s while idle and reports every 5 s while it prepares a document (writing a large one takes
 *  longer): silent for longer than this, it is not running. */
const SILENT_S = 60;

type Finished = "" | "done" | "failed" | "cancelled";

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

/** One stage of the queue: how many jobs are in it, and what they are. */
function Stage({ title, count, active, children }: { title: string; count: number; active?: boolean; children: ReactNode }) {
    return (
        <section className={cn("flex min-w-0 flex-1 flex-col gap-2 rounded-lg border p-4", active ? "border-primary/50" : "border-border")}>
            <h3 className="text-[13px] text-muted-foreground">{title}</h3>
            <div className="text-3xl font-semibold">{count}</div>
            {children}
        </section>
    );
}

const StageArrow = () => <ChevronRight aria-hidden className="h-5 w-5 shrink-0 rotate-90 self-center text-muted-foreground lg:rotate-0" />;

/** A stage's jobs by kind: the bar, and each kind named with its count. */
function Legend({ parts }: { parts: { label: string; count: number; tone: string }[] }) {
    return (
        <>
            <SegmentBar parts={parts} />
            <ul className="flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-muted-foreground">
                {parts.map((p) => (
                    <li key={p.label} className="flex items-center gap-1.5 tabular-nums">
                        <span aria-hidden className={cn("h-2 w-2 rounded-full", p.tone)} />
                        {p.count} {p.label}
                    </li>
                ))}
            </ul>
        </>
    );
}

/** The intake queue: the jobs waiting, running and done in the last day, whether the ingest worker is alive, what waits
 *  in which order, and the jobs finished lately with their errors. Refreshes on its own; queued and running jobs can be
 *  cancelled, and the whole ingest stopped and started. */
export default function QueuePage() {
    const { t } = useI18n();
    const [queue, setQueue] = useState<Queue | null>(null);
    const [finished, setFinished] = useState<Finished>("");
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
    const [switching, setSwitching] = useState(false);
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

    const setStopped = async (stop: boolean) => {
        setSwitching(true);
        try {
            await api.setIngestStopped(stop);
            setNotice(null);
            await load();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setSwitching(false);
    };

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
    const { now, running, next, stopped, last_day: day } = queue;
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
        silent !== null && silent > SILENT_S
            ? { ok: false, text: t("queue.workerSilent", { time: duration(silent) }) }
            : stopped
              ? { ok: false, text: t(running.length > 0 ? "queue.workerStopping" : "queue.workerStopped") }
              : running.length > 0
                ? { ok: true, text: t("queue.workerBusy") }
                : silent === null
                  ? { ok: queue.queued.total === 0, text: t("queue.workerUnseen") }
                  : { ok: true, text: t("queue.workerIdle") };

    return (
        <>
            <PageTitle title={t("queue.title")} hint={t("queue.hint")} />
            <Card>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
                    <div className="flex min-w-60 flex-1 items-center gap-2">
                        <span aria-hidden className={cn("h-2.5 w-2.5 shrink-0 rounded-full", worker.ok ? "bg-primary" : "bg-warning")} />
                        <h2 className="font-semibold">{t("queue.worker")}</h2>
                        <span className={cn("text-sm", worker.ok ? "text-muted-foreground" : "text-warning")}>{worker.text}</span>
                    </div>
                    {stopped ? (
                        <Button className="px-5! py-2.5! text-base!" busy={switching} onClick={() => setStopped(false)}>
                            <Play className="h-5 w-5" />
                            {t("queue.start")}
                        </Button>
                    ) : (
                        <Button variant="stop" className="px-5! py-2.5! text-base!" busy={switching} onClick={() => setStopped(true)}>
                            <OctagonX className="h-5 w-5" />
                            {t("queue.stop")}
                        </Button>
                    )}
                </div>
                {stopped && (
                    <p className="rounded-lg bg-warning-background px-3 py-2 text-sm text-warning">
                        {t("queue.stoppedBy", { user: stopped.by, time: formatDateTime(stopped.at) })}
                    </p>
                )}
                <div className="flex flex-col items-stretch gap-2 lg:flex-row">
                    <Stage title={t("queue.queued")} count={queue.queued.total}>
                        <Legend
                            parts={[
                                { label: t("queue.pushes"), count: queue.queued.pushes, tone: "bg-primary" },
                                { label: t("queue.reindexes"), count: queue.queued.reindexes, tone: "bg-muted-foreground/50" },
                            ]}
                        />
                    </Stage>
                    <StageArrow />
                    <Stage title={t("queue.running")} count={running.length} active={running.length > 0}>
                        {running.length === 0 && <p className="text-sm text-muted-foreground">{t("queue.noneRunning")}</p>}
                        {running.map((job) => (
                            <div key={job.id} className="flex flex-col gap-2">
                                <div className="text-sm">
                                    <Doc job={job} />
                                </div>
                                {job.pages_done !== null && job.pages_total !== null && (
                                    <SegmentBar parts={[{ count: job.pages_done, tone: "bg-primary" }]} total={job.pages_total} />
                                )}
                                <div className="flex items-center justify-between gap-3 text-[13px] text-muted-foreground">
                                    <span className="tabular-nums">
                                        <JobStep job={job} />
                                        {job.started_at && ` · ${duration(seconds(job.started_at, now))}`}
                                    </span>
                                    {cancelButton(job)}
                                </div>
                            </div>
                        ))}
                    </Stage>
                    <StageArrow />
                    <Stage title={t("queue.lastDay")} count={day.done + day.failed + day.cancelled}>
                        <Legend
                            parts={[
                                { label: t("queue.state.done"), count: day.done, tone: "bg-primary" },
                                { label: t("queue.state.failed"), count: day.failed, tone: "bg-destructive" },
                                { label: t("queue.state.cancelled"), count: day.cancelled, tone: "bg-muted-foreground/50" },
                            ]}
                        />
                    </Stage>
                </div>
                <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-[auto_1fr_auto_1fr]">
                    <dt className="text-muted-foreground">{t("queue.eta")}</dt>
                    <dd className="tabular-nums">{eta === null || eta === 0 ? "—" : `≈ ${duration(eta)}`}</dd>
                    <dt className="text-muted-foreground">{t("queue.doneLastHour")}</dt>
                    <dd className="tabular-nums">{day.done_last_hour}</dd>
                    <dt className="text-muted-foreground">{t("queue.medianRun")}</dt>
                    <dd className="tabular-nums">{day.median_run_seconds === null ? "—" : duration(day.median_run_seconds)}</dd>
                    <dt className="text-muted-foreground">{t("queue.medianWait")}</dt>
                    <dd className="tabular-nums">{day.median_wait_seconds === null ? "—" : duration(day.median_wait_seconds)}</dd>
                </dl>
                <p className="text-[12px] text-muted-foreground">{t("queue.statsHint")}</p>
                <Notice notice={notice} />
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
        </>
    );
}

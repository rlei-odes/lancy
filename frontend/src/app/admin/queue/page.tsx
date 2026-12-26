"use client";

import { ReactNode, useCallback, useEffect, useState } from "react";
import { ChevronRight, Moon, OctagonX, Play, RotateCcw } from "lucide-react";
import { api, EntityQueue, EntityQueueJob, NightWindowConfig, Queue, QueueJob } from "@/lib/api";
import { formatDateTime } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Button, Card, errorText, Field, input, Notice, PageTitle } from "@/components/admin-ui";
import { duration, JobStep, seconds, SegmentBar } from "@/components/job-progress";
import { Select } from "@/components/select";

/** How often the page asks for the queue again. */
const REFRESH_MS = 3000;
/** Default number of finished rows shown before expanding. */
const FINISHED_COMPACT = 15;
/** The worker polls every 2 s while idle and reports every 5 s while it prepares a document (writing a large one takes
 *  longer): silent for longer than this, it is not running. */
const SILENT_S = 60;

type Finished = "" | "done" | "failed" | "cancelled";
type QueueTab = "intake" | "entities";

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
    const [tab, setTab] = useState<QueueTab>("intake");
    const [queue, setQueue] = useState<Queue | null>(null);
    const [entityQueue, setEntityQueue] = useState<EntityQueue | null>(null);
    const [finished, setFinished] = useState<Finished>("");
    const [entityFinished, setEntityFinished] = useState<Finished>("");
    const [showAllFinished, setShowAllFinished] = useState(false);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
    const [switching, setSwitching] = useState(false);
    const [cancelling, setCancelling] = useState<string | null>(null);

    const load = useCallback(
        () =>
            Promise.all([api.queue(finished), api.entityQueue(entityFinished, 50).catch(() => null)])
                .then(([q, eq]) => {
                    setQueue(q);
                    if (eq) setEntityQueue(eq);
                    setNotice((n) => (n?.ok === false ? null : n));
                })
                .catch((e) => setNotice({ ok: false, text: errorText(e) })),
        [finished, entityFinished],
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

    const runIntakeNow = async () => {
        setSwitching(true);
        try {
            await api.runIngestNow();
            setNotice({ ok: true, text: t("entityQueue.intakeRunNowStarted") });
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
                : queue.run_now
                  ? { ok: true, text: t("entityQueue.statusDraining") }
                  : queue.night_window_holding
                    ? {
                          ok: true,
                          text: t("entityQueue.statusWaiting", {
                              time: queue.night_window_next_start ? formatDateTime(queue.night_window_next_start) : "",
                          }),
                      }
                    : silent === null
                      ? { ok: queue.queued.total === 0, text: t("queue.workerUnseen") }
                      : { ok: true, text: t("queue.workerIdle") };

    const intakeActive = queue.queued.total + running.length;
    const entityActive = entityQueue ? entityQueue.queued.total + entityQueue.running.length : 0;
    const entityFailed = entityQueue ? entityQueue.last_day.failed : 0;
    const shownFinished = showAllFinished ? queue.finished : queue.finished.slice(0, FINISHED_COMPACT);

    return (
        <>
            <PageTitle title={t("queue.title")} hint={t("queue.hint")} />
            <div className="flex w-fit gap-1 rounded-lg bg-muted p-1 text-sm">
                <button
                    type="button"
                    onClick={() => setTab("intake")}
                    className={cn(
                        "flex items-center gap-2 rounded-md px-3.5 py-1.5 transition-colors",
                        tab === "intake" ? "bg-card font-medium shadow-sm" : "text-muted-foreground hover:text-foreground",
                    )}
                >
                    {t("entityQueue.tabIntake")}
                    {intakeActive > 0 && (
                        <span className="rounded-full bg-primary/15 px-1.5 text-[11px] font-medium tabular-nums text-primary">
                            {intakeActive}
                        </span>
                    )}
                </button>
                <button
                    type="button"
                    onClick={() => setTab("entities")}
                    className={cn(
                        "flex items-center gap-2 rounded-md px-3.5 py-1.5 transition-colors",
                        tab === "entities" ? "bg-card font-medium shadow-sm" : "text-muted-foreground hover:text-foreground",
                    )}
                >
                    {t("entityQueue.tabEntities")}
                    {entityActive > 0 && (
                        <span className="rounded-full bg-primary/15 px-1.5 text-[11px] font-medium tabular-nums text-primary">
                            {entityActive}
                        </span>
                    )}
                    {entityFailed > 0 && (
                        <span className="rounded-full bg-destructive/15 px-1.5 text-[11px] font-medium tabular-nums text-destructive">
                            {entityFailed}
                        </span>
                    )}
                </button>
            </div>

            {tab === "entities" ? (
                <EntityQueueSection eq={entityQueue} finished={entityFinished} onFinished={setEntityFinished} onReload={load} />
            ) : (
                <>
                    <Card>
                        <div className="flex min-h-9 flex-wrap items-center gap-x-4 gap-y-3">
                            <div className="flex min-w-60 flex-1 items-center gap-2">
                                <span
                                    aria-hidden
                                    className={cn("h-2.5 w-2.5 shrink-0 rounded-full", worker.ok ? "bg-primary" : "bg-warning")}
                                />
                                <h2 className="font-semibold">{t("queue.worker")}</h2>
                                <span className={cn("text-sm", worker.ok ? "text-muted-foreground" : "text-warning")}>{worker.text}</span>
                            </div>
                            <div className="flex flex-wrap items-center gap-2">
                                {queue.night_window_holding && (
                                    <Button
                                        variant="secondary"
                                        busy={switching}
                                        disabled={!!stopped || queue.queued.total === 0 || !!queue.run_now}
                                        onClick={runIntakeNow}
                                    >
                                        <Play className="h-4 w-4" />
                                        {queue.run_now ? t("entityQueue.draining") : t("entityQueue.runNow")}
                                    </Button>
                                )}
                                {stopped ? (
                                    <Button busy={switching} onClick={() => setStopped(false)}>
                                        <Play className="h-4 w-4" />
                                        {t("queue.start")}
                                    </Button>
                                ) : (
                                    <Button variant="stop" busy={switching} onClick={() => setStopped(true)}>
                                        <OctagonX className="h-4 w-4" />
                                        {t("queue.stop")}
                                    </Button>
                                )}
                            </div>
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
                                    <p className="text-sm text-muted-foreground">
                                        {t("queue.more", { count: queue.queued.total - next.length })}
                                    </p>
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
                            <>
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
                                        {shownFinished.map((job) => (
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
                                                    <span className={cn(chip, stateChip[job.state])}>
                                                        {t(`queue.state.${job.state}` as Key)}
                                                    </span>
                                                </td>
                                                <td className="py-1.5 text-right tabular-nums">
                                                    {job.started_at && job.finished_at
                                                        ? duration(seconds(job.started_at, job.finished_at))
                                                        : "—"}
                                                </td>
                                                <td className="py-1.5 text-right tabular-nums">
                                                    {job.finished_at && formatDateTime(job.finished_at)}
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                                {queue.finished.length > FINISHED_COMPACT && (
                                    <button
                                        type="button"
                                        onClick={() => setShowAllFinished((v) => !v)}
                                        className="self-start text-xs font-medium text-primary hover:underline"
                                    >
                                        {showAllFinished
                                            ? t("entityQueue.showLess")
                                            : `${t("entityQueue.showMore")} (${queue.finished.length})`}
                                    </button>
                                )}
                            </>
                        )}
                    </Card>
                </>
            )}
        </>
    );
}

function entityTargetLabel(job: EntityQueueJob): string {
    const target = job.target;
    if (typeof target.key === "string") {
        const prefix = typeof target.type === "string" ? `${target.type}:` : "";
        const label = typeof target.label === "string" && target.label ? ` — ${target.label}` : "";
        return `${prefix}${target.key}${label}`;
    }
    if (typeof target.doc === "string") return target.doc;
    return JSON.stringify(target);
}

function entityStatsSummary(stats: Record<string, unknown>): string {
    const parts: string[] = [];
    if (typeof stats.candidates === "number") parts.push(`${stats.candidates} docs`);
    if (typeof stats.chunks_tagged === "number") parts.push(`${stats.chunks_tagged} chunks`);
    if (typeof stats.events_saved === "number") parts.push(`${stats.events_saved} events`);
    if (typeof stats.chars === "number") parts.push(`${stats.chars} chars`);
    if (typeof stats.citations === "number") parts.push(`${stats.citations} citations`);
    if (stats.unchanged === true) parts.push("unchanged");
    if (typeof stats.skipped === "string") parts.push(stats.skipped);
    return parts.join(" · ");
}

/** Entity & Timeline Queue section + Night Window configuration (ADR 0005). */
function EntityQueueSection({
    eq,
    finished,
    onFinished,
    onReload,
}: {
    eq: EntityQueue | null;
    finished: Finished;
    onFinished: (f: Finished) => void;
    onReload: () => Promise<void>;
}) {
    const { t } = useI18n();
    const [showAllFinished, setShowAllFinished] = useState(false);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
    const [busy, setBusy] = useState(false);
    const [savingWindow, setSavingWindow] = useState(false);
    const [cancelling, setCancelling] = useState<string | null>(null);
    const [windowForm, setWindowForm] = useState<NightWindowConfig | null>(() =>
        eq
            ? {
                  enabled: eq.night_window.enabled,
                  start: eq.night_window.start,
                  end: eq.night_window.end,
                  timezone: eq.night_window.timezone,
                  mode: eq.night_window.mode,
                  include_intake: !!eq.night_window.include_intake,
                  brief_language: eq.night_window.brief_language ?? "auto",
              }
            : null,
    );

    useEffect(() => {
        if (eq && !windowForm) {
            setWindowForm({
                enabled: eq.night_window.enabled,
                start: eq.night_window.start,
                end: eq.night_window.end,
                timezone: eq.night_window.timezone,
                mode: eq.night_window.mode,
                include_intake: !!eq.night_window.include_intake,
                brief_language: eq.night_window.brief_language ?? "auto",
            });
        }
    }, [eq, windowForm]);

    const togglePause = async (pause: boolean) => {
        setBusy(true);
        try {
            await api.setEntityQueuePaused(pause);
            setNotice(null);
            await onReload();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setBusy(false);
    };

    const runNow = async () => {
        setBusy(true);
        try {
            await api.runEntityQueueNow();
            setNotice({ ok: true, text: t("entityQueue.runNowStarted") });
            await onReload();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setBusy(false);
    };

    const retryFailed = async () => {
        setBusy(true);
        try {
            const res = await api.retryFailedEntityJobs();
            setNotice({ ok: true, text: t("entityQueue.retriedFailed", { count: res.requeued }) });
            await onReload();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setBusy(false);
    };

    const cancel = async (job: EntityQueueJob) => {
        setCancelling(job.id);
        try {
            await api.cancelEntityJob(job.id);
            await onReload();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setCancelling(null);
    };

    const saveWindow = async () => {
        if (!windowForm) return;
        setSavingWindow(true);
        try {
            await api.setNightWindow(windowForm);
            setNotice({ ok: true, text: t("entityQueue.saved") });
            await onReload();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setSavingWindow(false);
    };

    if (!eq || !windowForm) return null;

    const nw = eq.night_window;
    const status = eq.paused
        ? { ok: false, text: t("entityQueue.statusPaused") }
        : eq.running.length > 0
          ? { ok: true, text: t("entityQueue.statusRunning") }
          : eq.run_now
            ? { ok: true, text: t("entityQueue.statusDraining") }
            : nw.enabled && !nw.active_now && eq.queued.total > 0
              ? { ok: true, text: t("entityQueue.statusWaiting", { time: nw.next_start ? formatDateTime(nw.next_start) : nw.start }) }
              : { ok: true, text: t("entityQueue.statusIdle") };

    const windowDirty =
        windowForm.enabled !== nw.enabled ||
        windowForm.start !== nw.start ||
        windowForm.end !== nw.end ||
        windowForm.timezone !== nw.timezone ||
        windowForm.mode !== nw.mode ||
        windowForm.include_intake !== !!nw.include_intake ||
        windowForm.brief_language !== (nw.brief_language ?? "auto");

    const hasFailed = eq.last_day.failed > 0 || eq.finished.some((j) => j.state === "failed");
    const shownFinished = showAllFinished ? eq.finished : eq.finished.slice(0, FINISHED_COMPACT);

    return (
        <>
            <Card>
                <div className="flex min-h-9 flex-wrap items-center gap-x-4 gap-y-3">
                    <div className="flex min-w-60 flex-1 items-center gap-2">
                        <span aria-hidden className={cn("h-2.5 w-2.5 shrink-0 rounded-full", status.ok ? "bg-primary" : "bg-warning")} />
                        <h2 className="font-semibold">{t("entityQueue.title")}</h2>
                        <span className={cn("text-sm", status.ok ? "text-muted-foreground" : "text-warning")}>{status.text}</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                        {hasFailed && (
                            <Button variant="secondary" busy={busy} onClick={retryFailed}>
                                <RotateCcw className="h-4 w-4" />
                                {t("entityQueue.retryFailed")}
                            </Button>
                        )}
                        <Button
                            variant="secondary"
                            busy={busy}
                            disabled={!!eq.paused || eq.queued.total === 0 || eq.run_now}
                            onClick={runNow}
                        >
                            <Play className="h-4 w-4" />
                            {eq.run_now ? t("entityQueue.draining") : t("entityQueue.runNow")}
                        </Button>
                        {eq.paused ? (
                            <Button busy={busy} onClick={() => togglePause(false)}>
                                <Play className="h-4 w-4" />
                                {t("entityQueue.resume")}
                            </Button>
                        ) : (
                            <Button variant="stop" busy={busy} onClick={() => togglePause(true)}>
                                <OctagonX className="h-4 w-4" />
                                {t("entityQueue.pause")}
                            </Button>
                        )}
                    </div>
                </div>
                {eq.paused && (
                    <p className="rounded-lg bg-warning-background px-3 py-2 text-sm text-warning">
                        {t("entityQueue.pausedBy", { user: eq.paused.by, time: formatDateTime(eq.paused.at) })}
                    </p>
                )}
                <div className="flex flex-col items-stretch gap-2 lg:flex-row">
                    <Stage title={t("queue.queued")} count={eq.queued.total}>
                        <Legend
                            parts={[
                                { label: t("entityQueue.linking"), count: eq.queued.linking, tone: "bg-primary" },
                                { label: t("entityQueue.summarizing"), count: eq.queued.summarizing, tone: "bg-muted-foreground/50" },
                            ]}
                        />
                    </Stage>
                    <StageArrow />
                    <Stage title={t("queue.running")} count={eq.running.length} active={eq.running.length > 0}>
                        {eq.running.length === 0 && <p className="text-sm text-muted-foreground">{t("queue.noneRunning")}</p>}
                        {eq.running.map((job) => (
                            <div key={job.id} className="flex flex-col gap-1 text-sm">
                                <div className="flex items-center gap-2">
                                    <span className={cn(chip, "bg-primary/10 text-primary")}>
                                        {t(`entityQueue.kind.${job.kind}` as Key)}
                                    </span>
                                    <span className="truncate">{entityTargetLabel(job)}</span>
                                </div>
                                {job.started_at && (
                                    <span className="text-[12px] tabular-nums text-muted-foreground">
                                        {duration(seconds(job.started_at, eq.now))}
                                    </span>
                                )}
                            </div>
                        ))}
                    </Stage>
                    <StageArrow />
                    <Stage title={t("queue.lastDay")} count={eq.last_day.done + eq.last_day.failed + eq.last_day.cancelled}>
                        <Legend
                            parts={[
                                { label: t("entityQueue.state.done"), count: eq.last_day.done, tone: "bg-primary" },
                                { label: t("queue.state.failed"), count: eq.last_day.failed, tone: "bg-destructive" },
                                { label: t("queue.state.cancelled"), count: eq.last_day.cancelled, tone: "bg-muted-foreground/50" },
                            ]}
                        />
                    </Stage>
                </div>
                <Notice notice={notice} />
            </Card>

            <Card>
                <div className="flex items-start justify-between gap-3">
                    <div>
                        <h3 className="flex items-center gap-2 font-semibold">
                            <Moon className="h-4 w-4 text-muted-foreground" />
                            {t("entityQueue.nightWindow")}
                        </h3>
                        <p className="mt-1 text-[13px] text-muted-foreground">{t("entityQueue.nightWindowHint")}</p>
                    </div>
                    <span
                        className={cn(
                            chip,
                            !nw.enabled
                                ? "bg-muted text-muted-foreground"
                                : nw.active_now
                                  ? "bg-primary/10 text-primary"
                                  : "bg-muted text-muted-foreground",
                        )}
                    >
                        {!nw.enabled
                            ? t("entityQueue.windowOff")
                            : nw.active_now
                              ? t("entityQueue.windowActive")
                              : t("entityQueue.windowNext", { time: nw.next_start ? formatDateTime(nw.next_start) : nw.start })}
                    </span>
                </div>

                <label className="flex items-center gap-2 text-sm">
                    <input
                        type="checkbox"
                        className="h-4 w-4 accent-primary"
                        checked={windowForm.enabled}
                        onChange={(e) => setWindowForm({ ...windowForm, enabled: e.target.checked })}
                    />
                    {t("entityQueue.nightWindowEnabled")}
                </label>

                <div className="grid gap-4 sm:grid-cols-3">
                    <Field label={t("entityQueue.nightWindowStart")}>
                        <input
                            type="time"
                            className={input}
                            value={windowForm.start}
                            disabled={!windowForm.enabled}
                            onChange={(e) => setWindowForm({ ...windowForm, start: e.target.value })}
                        />
                    </Field>
                    <Field label={t("entityQueue.nightWindowEnd")}>
                        <input
                            type="time"
                            className={input}
                            value={windowForm.end}
                            disabled={!windowForm.enabled}
                            onChange={(e) => setWindowForm({ ...windowForm, end: e.target.value })}
                        />
                    </Field>
                    <Field label={t("entityQueue.nightWindowTimezone")}>
                        <input
                            type="text"
                            className={input}
                            value={windowForm.timezone}
                            disabled={!windowForm.enabled}
                            onChange={(e) => setWindowForm({ ...windowForm, timezone: e.target.value })}
                        />
                    </Field>
                </div>

                <Field label={t("entityQueue.nightWindowMode")}>
                    <Select
                        label={t("entityQueue.nightWindowMode")}
                        value={windowForm.mode}
                        disabled={!windowForm.enabled}
                        onChange={(v) => setWindowForm({ ...windowForm, mode: v as NightWindowConfig["mode"] })}
                        options={[
                            { value: "all", label: t("entityQueue.modeAll") },
                            { value: "summarize_only", label: t("entityQueue.modeSummarizeOnly") },
                        ]}
                    />
                </Field>

                <label className="flex items-start gap-2 text-sm">
                    <input
                        type="checkbox"
                        className="mt-0.5 h-4 w-4 accent-primary"
                        checked={windowForm.include_intake}
                        disabled={!windowForm.enabled}
                        onChange={(e) => setWindowForm({ ...windowForm, include_intake: e.target.checked })}
                    />
                    <span className="flex flex-col gap-0.5">
                        <span>{t("entityQueue.nightWindowIncludeIntake")}</span>
                        <span className="text-[12px] text-muted-foreground">{t("entityQueue.nightWindowIncludeIntakeHint")}</span>
                    </span>
                </label>

                <Field label={t("entityQueue.briefLanguage")} hint={t("entityQueue.briefLanguageHint")}>
                    <Select
                        label={t("entityQueue.briefLanguage")}
                        value={windowForm.brief_language}
                        onChange={(v) => setWindowForm({ ...windowForm, brief_language: v as NightWindowConfig["brief_language"] })}
                        options={[
                            { value: "auto", label: t("entityQueue.briefLang.auto") },
                            { value: "de", label: t("entityQueue.briefLang.de") },
                            { value: "en", label: t("entityQueue.briefLang.en") },
                            { value: "fr", label: t("entityQueue.briefLang.fr") },
                            { value: "it", label: t("entityQueue.briefLang.it") },
                        ]}
                    />
                </Field>

                <div>
                    <Button busy={savingWindow} disabled={!windowDirty} onClick={saveWindow}>
                        {t("setup.save")}
                    </Button>
                </div>
            </Card>

            <Card>
                <h3 className="font-semibold">{t("queue.next")}</h3>
                {eq.next.length === 0 ? (
                    <p className="text-sm text-muted-foreground">{t("entityQueue.empty")}</p>
                ) : (
                    <table className="w-full table-fixed text-sm">
                        <thead className="text-left text-[12px] text-muted-foreground">
                            <tr>
                                <th className="w-36 py-1 font-medium">{t("entityQueue.kind")}</th>
                                <th className="py-1 font-medium">{t("entityQueue.target")}</th>
                                <th className="w-24 py-1 text-right font-medium">{t("queue.waiting")}</th>
                                <th className="w-28 py-1" />
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-border">
                            {eq.next.map((job) => (
                                <tr key={job.id}>
                                    <td className="py-1.5">
                                        <span className={cn(chip, "bg-muted text-muted-foreground")}>
                                            {t(`entityQueue.kind.${job.kind}` as Key)}
                                        </span>
                                    </td>
                                    <td className="truncate py-1.5 pr-3">{entityTargetLabel(job)}</td>
                                    <td className="py-1.5 text-right tabular-nums" title={formatDateTime(job.created_at)}>
                                        {duration(seconds(job.created_at, eq.now))}
                                    </td>
                                    <td className="py-1.5 text-right">
                                        <Button
                                            variant="secondary"
                                            className="px-2.5 py-1 text-[13px]"
                                            busy={cancelling === job.id}
                                            onClick={() => cancel(job)}
                                        >
                                            {t("queue.cancel")}
                                        </Button>
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                )}
            </Card>

            <Card>
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <h3 className="font-semibold">{t("queue.finished")}</h3>
                    <Select
                        label={t("queue.finished")}
                        value={finished}
                        onChange={(v) => onFinished(v as Finished)}
                        options={[
                            { value: "", label: t("queue.all") },
                            { value: "done", label: t("entityQueue.state.done") },
                            { value: "failed", label: t("queue.state.failed") },
                            { value: "cancelled", label: t("queue.state.cancelled") },
                        ]}
                    />
                </div>
                {eq.finished.length === 0 ? (
                    <p className="text-sm text-muted-foreground">{t("entityQueue.noneFinished")}</p>
                ) : (
                    <>
                        <table className="w-full table-fixed text-sm">
                            <thead className="text-left text-[12px] text-muted-foreground">
                                <tr>
                                    <th className="w-36 py-1 font-medium">{t("entityQueue.kind")}</th>
                                    <th className="py-1 font-medium">{t("entityQueue.target")}</th>
                                    <th className="w-28 py-1 font-medium">{t("queue.outcome")}</th>
                                    <th className="w-44 py-1 text-right font-medium">{t("queue.finishedAt")}</th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-border">
                                {shownFinished.map((job) => (
                                    <tr key={job.id} className="align-top">
                                        <td className="py-1.5">
                                            <span className={cn(chip, "bg-muted text-muted-foreground")}>
                                                {t(`entityQueue.kind.${job.kind}` as Key)}
                                            </span>
                                        </td>
                                        <td className="py-1.5 pr-3">
                                            <div className="truncate">{entityTargetLabel(job)}</div>
                                            {entityStatsSummary(job.stats) && (
                                                <div className="text-[12px] text-muted-foreground">{entityStatsSummary(job.stats)}</div>
                                            )}
                                            {job.error && job.state !== "cancelled" && (
                                                <div className="mt-1 whitespace-pre-wrap break-words text-[12px] text-destructive">
                                                    {job.error}
                                                </div>
                                            )}
                                        </td>
                                        <td className="py-1.5">
                                            <span className={cn(chip, stateChip[job.state])}>
                                                {t((job.state === "done" ? "entityQueue.state.done" : `queue.state.${job.state}`) as Key)}
                                            </span>
                                        </td>
                                        <td className="py-1.5 text-right tabular-nums">
                                            {job.finished_at && formatDateTime(job.finished_at)}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                        {eq.finished.length > FINISHED_COMPACT && (
                            <button
                                type="button"
                                onClick={() => setShowAllFinished((v) => !v)}
                                className="self-start text-xs font-medium text-primary hover:underline"
                            >
                                {showAllFinished ? t("entityQueue.showLess") : `${t("entityQueue.showMore")} (${eq.finished.length})`}
                            </button>
                        )}
                    </>
                )}
            </Card>
        </>
    );
}

"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft, Plus } from "lucide-react";
import { api, BatchJob, Me } from "@/lib/api";
import { formatDate } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/cn";
import { Button, Card, errorText, input, PageTitle } from "@/components/admin-ui";
import { Select } from "@/components/select";
import { UserMenu } from "@/components/user-menu";
import { DocumentPicker } from "@/components/batch/document-picker";
import { QuestionEditor, Row, emptyRow, toQuestion, rowValid } from "@/components/batch/question-editor";
import { JobView, Progress, done, total } from "@/components/batch/job-view";

function NewJob({ kbs, onStarted }: { kbs: Me["kbs"]; onStarted: (job: BatchJob) => void }) {
    const { t } = useI18n();
    const [kb, setKb] = useState(kbs[0]?.name ?? "");
    const [docs, setDocs] = useState<Set<string>>(new Set());
    const [rows, setRows] = useState<Row[]>([emptyRow()]);
    const [title, setTitle] = useState("");
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const valid = !!kb && docs.size > 0 && rows.every(rowValid);
    const start = async () => {
        setBusy(true);
        setError(null);
        try {
            onStarted(await api.startBatch({ kb, title: title.trim(), questions: rows.map(toQuestion), docs: [...docs] }));
        } catch (e) {
            setError(errorText(e));
        }
        setBusy(false);
    };

    return (
        <>
            <PageTitle title={t("batch.new")} hint={t("batch.hint")} />
            <Card>
                <h2 className="font-semibold">{t("batch.documents")}</h2>
                <Select
                    className="w-64"
                    value={kb}
                    label={t("chat.kb")}
                    onChange={(v) => {
                        setKb(v);
                        setDocs(new Set());
                    }}
                    options={kbs.map((k) => ({ value: k.name, label: k.title }))}
                />
                {kb && <DocumentPicker key={kb} kb={kb} selected={docs} onChange={setDocs} />}
            </Card>
            <Card>
                <div>
                    <h2 className="font-semibold">{t("batch.questions")}</h2>
                    <p className="mt-1 text-[13px] text-muted-foreground">{t("batch.questionsHint")}</p>
                </div>
                <QuestionEditor rows={rows} onChange={setRows} />
            </Card>
            <Card>
                <label className="flex flex-col gap-1 text-sm">
                    <span className="font-medium">{t("batch.titleLabel")}</span>
                    <input
                        className={input}
                        value={title}
                        onChange={(e) => setTitle(e.target.value)}
                        placeholder={t("batch.titlePlaceholder")}
                        maxLength={200}
                    />
                </label>
                <div className="flex flex-wrap items-center gap-3">
                    <Button onClick={start} disabled={!valid || busy}>
                        {t("batch.start")}
                    </Button>
                    <span className="text-sm text-muted-foreground">{t("batch.size", { docs: docs.size, questions: rows.length })}</span>
                    {error && <span className="text-sm text-destructive">{error}</span>}
                </div>
            </Card>
        </>
    );
}

function Batch() {
    const { t } = useI18n();
    const { me, logout } = useSession();
    const params = useSearchParams();
    const router = useRouter();
    const selected = params.get("job");
    const [jobs, setJobs] = useState<BatchJob[]>([]);
    const [jobsError, setJobsError] = useState<string | null>(null);

    const loadJobs = useCallback(
        () =>
            api
                .batchJobs()
                .then((list) => {
                    setJobs(list);
                    setJobsError(null);
                })
                .catch((e) => setJobsError(errorText(e))),
        [],
    );
    // After the session: without one, useSession leads to the login page.
    useEffect(() => {
        if (me) loadJobs();
    }, [me, loadJobs]);
    const running = useMemo(() => jobs.some((j) => j.status === "running"), [jobs]);
    useEffect(() => {
        if (!running) return;
        const timer = setInterval(loadJobs, 5000);
        return () => clearInterval(timer);
    }, [running, loadJobs]);

    const open = (id: string | null) => router.replace(id ? `/batch?job=${encodeURIComponent(id)}` : "/batch", { scroll: false });

    if (!me) return null;
    return (
        <main className="flex h-dvh w-full overflow-hidden text-base">
            <nav className="flex w-[264px] shrink-0 flex-col gap-3 border-r border-border bg-muted/40 p-3">
                <div className="flex items-center gap-2 px-2 py-1">
                    <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary text-sm font-semibold text-primary-foreground">L</span>
                    <span className="font-semibold">{t("batch.title")}</span>
                </div>
                <Link
                    href="/"
                    className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-sm font-medium shadow-sm hover:bg-muted"
                >
                    <ArrowLeft className="h-4 w-4" />
                    {t("admin.backToChat")}
                </Link>
                <button
                    type="button"
                    onClick={() => open(null)}
                    className={cn("flex items-center gap-2 rounded-lg px-2.5 py-2 text-left text-sm hover:bg-muted", !selected && "bg-muted font-medium")}
                >
                    <Plus className="h-4 w-4 text-muted-foreground" />
                    {t("batch.new")}
                </button>
                <div className="px-2.5 pt-2 text-[12px] font-medium text-muted-foreground">{t("batch.jobs")}</div>
                <div className="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto">
                    {jobsError && <p className="px-2.5 text-[13px] text-destructive">{jobsError}</p>}
                    {jobs.length === 0 && !jobsError && <p className="px-2.5 text-[13px] text-muted-foreground">{t("batch.noJobs")}</p>}
                    {jobs.map((j) => (
                        <button
                            key={j.id}
                            type="button"
                            onClick={() => open(j.id)}
                            aria-current={selected === j.id ? "page" : undefined}
                            className={cn("flex flex-col gap-1 rounded-lg px-2.5 py-2 text-left hover:bg-muted", selected === j.id && "bg-muted")}
                        >
                            <span className="truncate text-sm font-medium">{j.title || t("batch.untitled", { date: formatDate(j.created_at) })}</span>
                            <Progress job={j} />
                            <span className="text-[12px] text-muted-foreground">
                                {t("batch.progress", { done: done(j), total: total(j) })} · {t(`batch.status.${j.status}` as Key)}
                            </span>
                        </button>
                    ))}
                </div>
                <UserMenu me={me} onLogout={logout} here="batch" />
            </nav>
            <section className="flex-1 overflow-y-auto px-6 py-8">
                <div className="mx-auto flex max-w-[1100px] flex-col gap-4">
                    {selected ? (
                        <JobView
                            key={selected}
                            id={selected}
                            kbTitle={(kb) => me.kbs.find((k) => k.name === kb)?.title ?? kb}
                            onChanged={loadJobs}
                            onDeleted={() => loadJobs().then(() => open(null))}
                        />
                    ) : me.kbs.length === 0 ? (
                        <p className="text-muted-foreground">{t("chat.noKb")}</p>
                    ) : (
                        <NewJob
                            kbs={me.kbs}
                            onStarted={(job) => {
                                loadJobs();
                                open(job.id);
                            }}
                        />
                    )}
                </div>
            </section>
        </main>
    );
}

/** Batch analysis: the same questions over many documents, as jobs on the server. */
export default function BatchPage() {
    return (
        <Suspense>
            <Batch />
        </Suspense>
    );
}

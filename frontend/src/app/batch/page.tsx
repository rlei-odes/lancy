"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Plus } from "lucide-react";
import { api, BatchAsk, BatchJob, Me, QuestionSet } from "@/lib/api";
import { keepKb, pickKb } from "@/lib/answer-options";
import { formatDate } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/cn";
import { Button, Card, errorText, input, PageTitle } from "@/components/admin-ui";
import { Select } from "@/components/select";
import { AppFrame, BackToChat, FrameContent, navItem, Sidebar } from "@/components/app-frame";
import { DocumentPicker } from "@/components/batch/document-picker";
import { QuestionEditor, Row, SetPicker, emptyRow, toQuestion, toRow, rowValid } from "@/components/batch/question-editor";
import { JobView, Progress, done, total } from "@/components/batch/job-view";

function NewJob({ kbs, onStarted }: { kbs: Me["kbs"]; onStarted: (job: BatchJob) => void }) {
    const { t } = useI18n();
    const [kb, setKb] = useState(() => pickKb(kbs));
    const [docs, setDocs] = useState<Set<string>>(new Set());
    const [direct, setDirect] = useState(false);
    const [rows, setRows] = useState<Row[]>([emptyRow()]);
    const [instruction, setInstruction] = useState("");
    const [title, setTitle] = useState("");
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState<string | null>(null);

    // What the job asks, or null while it is not complete.
    const ask: BatchAsk | null = direct
        ? instruction.trim()
            ? { questions: [], instruction: instruction.trim() }
            : null
        : rows.every(rowValid)
          ? { questions: rows.map(toQuestion) }
          : null;
    const valid = !!kb && docs.size > 0 && ask !== null;
    const load = (set: QuestionSet) => {
        setDirect(!!set.instruction);
        if (set.instruction) setInstruction(set.instruction);
        else setRows(set.questions.map(toRow));
    };
    const start = async () => {
        if (!ask) return;
        setBusy(true);
        setError(null);
        try {
            onStarted(await api.startBatch({ kb, title: title.trim(), docs: [...docs], ...ask }));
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
                        keepKb(v);
                        setKb(v);
                        setDocs(new Set());
                    }}
                    options={kbs.map((k) => ({ value: k.name, label: k.title }))}
                />
                {kb && <DocumentPicker key={kb} kb={kb} selected={docs} onChange={setDocs} />}
            </Card>
            <Card>
                <div className="flex gap-1 text-sm" role="tablist">
                    {([false, true] as const).map((d) => (
                        <button
                            key={String(d)}
                            type="button"
                            role="tab"
                            aria-selected={direct === d}
                            onClick={() => setDirect(d)}
                            className={cn(
                                "rounded-lg px-2.5 py-1",
                                direct === d ? "bg-muted font-medium" : "text-muted-foreground hover:bg-muted",
                            )}
                        >
                            {t(d ? "batch.direct" : "batch.questions")}
                        </button>
                    ))}
                </div>
                <p className="text-[13px] text-muted-foreground">{t(direct ? "batch.directHint" : "batch.questionsHint")}</p>
                <SetPicker ask={ask} onLoad={load} />
                {direct ? (
                    <textarea
                        rows={6}
                        value={instruction}
                        onChange={(e) => setInstruction(e.target.value)}
                        maxLength={4000}
                        placeholder={t("batch.instructionPlaceholder")}
                        aria-label={t("batch.instruction")}
                        className={cn(input, "h-auto py-2")}
                    />
                ) : (
                    <QuestionEditor rows={rows} onChange={setRows} />
                )}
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
                    <span className="text-sm text-muted-foreground">
                        {direct ? t("batch.sizeDirect", { docs: docs.size }) : t("batch.size", { docs: docs.size, questions: rows.length })}
                    </span>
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
        <AppFrame
            sidebar={
                <Sidebar title={t("batch.title")} action={<BackToChat />} me={me} onLogout={logout} here="batch">
                    <button type="button" onClick={() => open(null)} className={navItem(!selected)}>
                        <Plus className="h-4 w-4 text-muted-foreground" />
                        {t("batch.new")}
                    </button>
                    <div className="px-2.5 pt-2 text-[12px] font-medium text-muted-foreground">{t("batch.jobs")}</div>
                    <div className="scrollbar-hide flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto">
                        {jobsError && <p className="px-2.5 text-[13px] text-destructive">{jobsError}</p>}
                        {jobs.length === 0 && !jobsError && <p className="px-2.5 text-[13px] text-muted-foreground">{t("batch.noJobs")}</p>}
                        {jobs.map((j) => (
                            <button
                                key={j.id}
                                type="button"
                                onClick={() => open(j.id)}
                                aria-current={selected === j.id ? "page" : undefined}
                                className={cn(
                                    "flex flex-col gap-1 rounded-lg px-2.5 py-2 text-left hover:bg-muted",
                                    selected === j.id && "bg-muted",
                                )}
                            >
                                <span className="truncate text-sm font-medium">
                                    {j.title || t("batch.untitled", { date: formatDate(j.created_at) })}
                                </span>
                                <Progress job={j} />
                                <span className="text-[12px] text-muted-foreground">
                                    {t("batch.progress", { done: done(j), total: total(j) })} · {t(`batch.status.${j.status}` as Key)}
                                </span>
                            </button>
                        ))}
                    </div>
                </Sidebar>
            }
        >
            <FrameContent className="max-w-[1100px] gap-4">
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
            </FrameContent>
        </AppFrame>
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

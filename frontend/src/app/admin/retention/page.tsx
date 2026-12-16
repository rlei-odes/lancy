"use client";

import { useEffect, useState } from "react";
import { api, Retention, RetentionCounts, RetentionPolicy } from "@/lib/api";
import { formatDateTime } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Button, Card, errorText, input, Notice, PageTitle, SaveButton } from "@/components/admin-ui";

type Rule = {
    field: "answers_months" | "llm_io_days" | "events_months" | "batch_months";
    label: Key;
    hint: Key;
    unit: Key;
    max: number;
    counts: (keyof RetentionCounts)[];
};

const RULES: Rule[] = [
    {
        field: "answers_months",
        label: "retention.answers",
        hint: "retention.answersHint",
        unit: "retention.months",
        max: 120,
        counts: ["conversations", "searches", "answer_records"],
    },
    {
        field: "llm_io_days",
        label: "retention.llmIo",
        hint: "retention.llmIoHint",
        unit: "retention.days",
        max: 365,
        counts: ["llm_exchanges"],
    },
    {
        field: "events_months",
        label: "retention.events",
        hint: "retention.eventsHint",
        unit: "retention.months",
        max: 120,
        counts: ["events"],
    },
    {
        field: "batch_months",
        label: "retention.batch",
        hint: "retention.batchHint",
        unit: "retention.months",
        max: 120,
        counts: ["batch_jobs"],
    },
];

/** The form: each rule on or off with its period as typed, so a field can be empty or invalid while edited. */
type Form = { auto: boolean } & Record<Rule["field"], { on: boolean; value: string }>;

const DEFAULTS: Record<Rule["field"], string> = { answers_months: "12", llm_io_days: "30", events_months: "12", batch_months: "6" };

function toForm(p: RetentionPolicy): Form {
    const rule = (f: Rule["field"]) => ({ on: p[f] !== null, value: p[f] !== null ? String(p[f]) : DEFAULTS[f] });
    return {
        auto: p.auto,
        answers_months: rule("answers_months"),
        llm_io_days: rule("llm_io_days"),
        events_months: rule("events_months"),
        batch_months: rule("batch_months"),
    };
}

const validPeriod = (v: string, max: number) => /^\d+$/.test(v) && Number(v) >= 1 && Number(v) <= max;

function toPolicy(f: Form): RetentionPolicy {
    const value = (r: Rule["field"]) => (f[r].on ? Number(f[r].value) : null);
    return {
        auto: f.auto,
        answers_months: value("answers_months"),
        llm_io_days: value("llm_io_days"),
        events_months: value("events_months"),
        batch_months: value("batch_months"),
    };
}

function useCounts() {
    const { t } = useI18n();
    return (
        c: Partial<RetentionCounts>,
        keys: (keyof RetentionCounts)[] = ["conversations", "searches", "answer_records", "llm_exchanges", "events", "batch_jobs"],
    ) =>
        keys
            .filter((k) => c[k])
            .map((k) => t(`retention.count.${k}`, { count: c[k]! }))
            .join(" · ");
}

/** Data retention: one rule each for chats with their answer records, LLM exchanges and log entries; applied daily or at once. */
export default function RetentionPage() {
    const { t } = useI18n();
    const counts = useCounts();
    const [saved, setSaved] = useState<Retention | null>(null);
    const [form, setForm] = useState<Form | null>(null);
    const [due, setDue] = useState<RetentionCounts | null>(null);
    const [busy, setBusy] = useState(false);
    const [confirm, setConfirm] = useState(false);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
    const [error, setError] = useState<string | null>(null);

    const load = (r: Retention) => {
        setSaved(r);
        setForm(toForm(r.policy));
        setDue(r.due);
    };

    useEffect(() => {
        api.retention()
            .then(load)
            .catch((e) => setError(errorText(e)));
    }, []);

    const valid = form !== null && RULES.every((r) => !form[r.field].on || validPeriod(form[r.field].value, r.max));
    const policy = form && valid ? toPolicy(form) : null;
    const key = JSON.stringify(policy);
    const dirty = saved !== null && policy !== null && key !== JSON.stringify(saved.policy);
    const formDirty = saved !== null && form !== null && (!valid || dirty);

    // What the rules as edited would remove now; fetched shortly after the last change.
    useEffect(() => {
        if (!policy || !saved) return;
        if (key === JSON.stringify(saved.policy)) {
            setDue(saved.due);
            return;
        }
        const timer = setTimeout(
            () =>
                api
                    .retentionDue(policy)
                    .then(setDue)
                    .catch((e) => setError(errorText(e))),
            300,
        );
        return () => clearTimeout(timer);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [key, saved]);

    if (error && !saved) return <p className="text-sm text-destructive">{error}</p>;
    if (!saved || !form) return null;

    const set = (f: Rule["field"], change: Partial<{ on: boolean; value: string }>) => {
        const next = { ...form, [f]: { ...form[f], ...change } };
        // Automatic runs need a rule to apply; with the last one off they go off too.
        if (!RULES.some((r) => next[r.field].on)) next.auto = false;
        setForm(next);
        setNotice(null);
    };
    const anyRule = RULES.some((r) => form[r.field].on);

    const save = async () => {
        if (!policy) return;
        setBusy(true);
        try {
            load(await api.setRetention(policy));
            setNotice({ ok: true, text: t("admin.saved") });
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setBusy(false);
    };

    const apply = async () => {
        setBusy(true);
        setConfirm(false);
        try {
            load(await api.applyRetention());
        } catch (e) {
            setError(errorText(e));
        }
        setBusy(false);
    };

    const dueText = counts(saved.due);
    const last = saved.last_run;
    const by = last ? (last.by ?? t("retention.automatic")) : "";

    return (
        <>
            <PageTitle title={t("retention.title")} hint={t("retention.hint")} />
            <Card>
                <h2 className="font-semibold">{t("retention.rules")}</h2>
                {RULES.map((r) => {
                    const rule = form[r.field];
                    const bad = rule.on && !validPeriod(rule.value, r.max);
                    const ruleDue = due && rule.on && !bad ? counts(due, r.counts) : "";
                    return (
                        <div
                            key={r.field}
                            className="flex flex-col gap-2 border-t border-border pt-4 first-of-type:border-t-0 first-of-type:pt-0"
                        >
                            <div className="font-medium">{t(r.label)}</div>
                            <p className="text-[13px] text-muted-foreground">{t(r.hint)}</p>
                            <div className="flex flex-wrap items-center gap-3 text-sm">
                                <label className="flex items-center gap-2">
                                    <input type="checkbox" checked={rule.on} onChange={(e) => set(r.field, { on: e.target.checked })} />
                                    {t("retention.deleteAfter")}
                                </label>
                                {rule.on ? (
                                    <>
                                        <div className="w-20">
                                            <input
                                                className={cn(input, "text-right tabular-nums", bad && "border-destructive")}
                                                inputMode="numeric"
                                                value={rule.value}
                                                aria-label={`${t(r.label)}: ${t(r.unit)}`}
                                                aria-invalid={bad}
                                                onChange={(e) => set(r.field, { value: e.target.value.trim() })}
                                            />
                                        </div>
                                        <span>{t(r.unit)}</span>
                                    </>
                                ) : (
                                    <span className="text-muted-foreground">{t("retention.keep")}</span>
                                )}
                            </div>
                            {bad && <span className="text-[12px] text-destructive">{t("retention.range", { min: 1, max: r.max })}</span>}
                            {rule.on && !bad && (
                                <span className="text-[12px] text-muted-foreground">
                                    {ruleDue ? t("retention.dueNow", { what: ruleDue }) : t("retention.nothingDue")}
                                </span>
                            )}
                        </div>
                    );
                })}
                <div className="flex items-start gap-3 border-t border-border pt-4 text-sm">
                    <input
                        id="retention-auto"
                        type="checkbox"
                        className="mt-1"
                        checked={form.auto}
                        disabled={!anyRule}
                        onChange={(e) => setForm({ ...form, auto: e.target.checked })}
                    />
                    <label htmlFor="retention-auto" className={cn("flex flex-col", !anyRule && "opacity-60")}>
                        <span className="font-medium">{t("retention.auto")}</span>
                        <span className="text-[13px] text-muted-foreground">
                            {t(anyRule ? "retention.autoHint" : "retention.autoNeedsRule")}
                        </span>
                    </label>
                </div>
                <div className="flex items-center gap-3">
                    <SaveButton dirty={formDirty} valid={valid} busy={busy} onSave={save} />
                    <Notice notice={notice} />
                </div>
            </Card>
            <Card>
                <div>
                    <h2 className="font-semibold">{t("retention.applyTitle")}</h2>
                    <p className="mt-1 text-[13px] text-muted-foreground">
                        {formDirty ? t("retention.applySaveFirst") : t("retention.applyHint")}
                    </p>
                </div>
                <p className="text-sm">{dueText ? t("retention.dueNow", { what: dueText }) : t("retention.nothingDue")}</p>
                {confirm ? (
                    <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm text-destructive">{t("retention.confirm")}</span>
                        <Button variant="danger" onClick={apply} disabled={busy}>
                            {t("retention.apply")}
                        </Button>
                        <Button variant="secondary" onClick={() => setConfirm(false)}>
                            {t("chat.cancel")}
                        </Button>
                    </div>
                ) : (
                    <Button
                        variant="danger"
                        className="self-start"
                        onClick={() => setConfirm(true)}
                        disabled={busy || formDirty || !dueText}
                    >
                        {t("retention.apply")}
                    </Button>
                )}
                <p className="text-[13px] text-muted-foreground">
                    {last
                        ? counts(last.counts)
                            ? t("retention.lastRun", { when: formatDateTime(last.at), by, what: counts(last.counts) })
                            : t("retention.lastRunNothing", { when: formatDateTime(last.at), by })
                        : t("retention.neverRun")}
                </p>
                {error && <p className="text-sm text-destructive">{error}</p>}
            </Card>
        </>
    );
}

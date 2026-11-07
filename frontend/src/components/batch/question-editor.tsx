"use client";

import { useCallback, useEffect, useState } from "react";
import { Plus, Trash, X } from "lucide-react";
import { api, BatchQuestion, QuestionSet, QuestionType } from "@/lib/api";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Button, errorText, input } from "@/components/admin-ui";
import { Select } from "@/components/select";

const TYPES: QuestionType[] = ["text", "boolean", "number", "choice"];

/** A question row as edited: the choices as typed. */
export type Row = { question: string; type: QuestionType; choices: string };

export const emptyRow = (): Row => ({ question: "", type: "text", choices: "" });
export const toRow = (q: BatchQuestion): Row => ({ question: q.question, type: q.type, choices: q.choices.join(", ") });
const choicesOf = (raw: string) => [
    ...new Set(
        raw
            .split(",")
            .map((c) => c.trim())
            .filter(Boolean),
    ),
];
export const toQuestion = (r: Row): BatchQuestion => ({ question: r.question.trim(), type: r.type, choices: r.type === "choice" ? choicesOf(r.choices) : [] });
export const rowValid = (r: Row) => r.question.trim().length > 0 && (r.type !== "choice" || choicesOf(r.choices).length >= 2);

/** The questions: rows of text and answer type; saved and loaded as named sets. */
export function QuestionEditor({ rows, onChange }: { rows: Row[]; onChange: (rows: Row[]) => void }) {
    const { t } = useI18n();
    const [sets, setSets] = useState<QuestionSet[]>([]);
    const [setName, setSetName] = useState("");
    const [loaded, setLoaded] = useState("");
    const [error, setError] = useState<string | null>(null);

    const loadSets = useCallback(
        () =>
            api
                .questionSets()
                .then(setSets)
                .catch((e) => setError(errorText(e))),
        [],
    );
    useEffect(() => {
        loadSets();
    }, [loadSets]);

    const set = (i: number, change: Partial<Row>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...change } : r)));
    const valid = rows.length > 0 && rows.every(rowValid);

    const save = async () => {
        try {
            await api.saveQuestionSet(setName.trim(), rows.map(toQuestion));
            setLoaded(setName.trim());
            setSetName("");
            await loadSets();
        } catch (e) {
            setError(errorText(e));
        }
    };
    const remove = async (name: string) => {
        try {
            await api.deleteQuestionSet(name);
            if (loaded === name) setLoaded("");
            await loadSets();
        } catch (e) {
            setError(errorText(e));
        }
    };

    return (
        <div className="flex flex-col gap-3">
            {sets.length > 0 && (
                <div className="flex flex-wrap items-center gap-2">
                    <Select
                        className="w-64"
                        value={loaded}
                        label={t("batch.loadSet")}
                        onChange={(name) => {
                            const s = sets.find((x) => x.name === name);
                            if (!s) return;
                            setLoaded(name);
                            onChange(s.questions.map(toRow));
                        }}
                        options={[{ value: "", label: t("batch.loadSet") }, ...sets.map((s) => ({ value: s.name, label: s.name }))]}
                    />
                    {loaded && (
                        <button
                            type="button"
                            aria-label={t("batch.deleteSet", { name: loaded })}
                            title={t("batch.deleteSet", { name: loaded })}
                            onClick={() => remove(loaded)}
                            className="rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-destructive"
                        >
                            <Trash className="h-4 w-4" />
                        </button>
                    )}
                </div>
            )}
            {rows.map((r, i) => {
                const fewChoices = r.type === "choice" && r.choices.trim() !== "" && choicesOf(r.choices).length < 2;
                return (
                    <div key={i} className="flex flex-col gap-2 rounded-lg border border-border p-3">
                        <div className="flex items-start gap-2">
                            <span className="mt-2 w-5 shrink-0 text-right font-mono text-[12px] text-muted-foreground">{i + 1}</span>
                            <div className="min-w-0 flex-1">
                                <input
                                    className={input}
                                    value={r.question}
                                    onChange={(e) => set(i, { question: e.target.value })}
                                    aria-label={t("batch.question", { n: i + 1 })}
                                    placeholder={t("batch.question", { n: i + 1 })}
                                />
                            </div>
                            <Select
                                className="w-36 shrink-0"
                                value={r.type}
                                label={t("batch.type")}
                                onChange={(v) => set(i, { type: v as QuestionType })}
                                options={TYPES.map((ty) => ({ value: ty, label: t(`batch.type.${ty}` as Key) }))}
                            />
                            <button
                                type="button"
                                aria-label={t("batch.removeQuestion", { n: i + 1 })}
                                disabled={rows.length === 1}
                                onClick={() => onChange(rows.filter((_, j) => j !== i))}
                                className="mt-1 rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-destructive disabled:opacity-30"
                            >
                                <X className="h-4 w-4" />
                            </button>
                        </div>
                        {r.type === "choice" && (
                            <div className="ml-7 mr-9 flex flex-col gap-1">
                                <input
                                    className={cn(input, fewChoices && "border-destructive")}
                                    value={r.choices}
                                    onChange={(e) => set(i, { choices: e.target.value })}
                                    placeholder={t("batch.choices")}
                                    aria-label={t("batch.choices")}
                                />
                                {fewChoices && <span className="text-[12px] text-destructive">{t("batch.choicesTooFew")}</span>}
                            </div>
                        )}
                    </div>
                );
            })}
            <div className="flex flex-wrap items-center gap-2">
                <Button variant="secondary" onClick={() => onChange([...rows, emptyRow()])} className="flex items-center gap-1.5">
                    <Plus className="h-4 w-4" />
                    {t("batch.addQuestion")}
                </Button>
                <div className="ml-auto flex items-center gap-2">
                    <div className="w-48">
                        <input className={input} value={setName} onChange={(e) => setSetName(e.target.value)} placeholder={t("batch.setName")} />
                    </div>
                    <Button variant="secondary" disabled={!valid || !setName.trim()} onClick={save}>
                        {t("batch.saveSet")}
                    </Button>
                </div>
            </div>
            {error && <p className="text-sm text-destructive">{error}</p>}
        </div>
    );
}

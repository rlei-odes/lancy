"use client";

import { useEffect, useState } from "react";
import { api, Retrieval, RetrievalSettings } from "@/lib/api";
import { Key, useI18n } from "@/lib/i18n";
import { Button, Card, errorText, Field, input, Notice, PageTitle, SaveButton } from "@/components/admin-ui";

type FieldName = keyof Retrieval;

/** Each setting with its bounds (lancy.retrieval_settings) and its text. */
const FIELDS: { name: FieldName; min: number; max: number; label: Key; hint: Key }[] = [
    { name: "rerank_candidates", min: 5, max: 300, label: "general.rerankCandidates", hint: "general.rerankCandidatesHint" },
    { name: "answer_passages", min: 3, max: 30, label: "general.answerPassages", hint: "general.answerPassagesHint" },
    { name: "agent_searches", min: 0, max: 10, label: "general.agentSearches", hint: "general.agentSearchesHint" },
];

const valid = (v: string, min: number, max: number) => /^\d+$/.test(v) && Number(v) >= min && Number(v) <= max;
const asForm = (r: Retrieval) => Object.fromEntries(FIELDS.map((f) => [f.name, String(r[f.name])])) as Record<FieldName, string>;

/** Settings of the whole deployment that admins change at runtime: for now, how many passages retrieval
 *  passes on at each step. */
export default function GeneralPage() {
    const { t } = useI18n();
    const [data, setData] = useState<RetrievalSettings | null>(null);
    const [form, setForm] = useState<Record<FieldName, string> | null>(null);
    const [busy, setBusy] = useState(false);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

    const show = (r: RetrievalSettings) => {
        setData(r);
        setForm(asForm(r.current));
    };
    useEffect(() => {
        api.retrievalSettings()
            .then(show)
            .catch((e) => setNotice({ ok: false, text: errorText(e) }));
    }, []);

    if (!data || !form) return <Notice notice={notice} />;
    const allValid = FIELDS.every((f) => valid(form[f.name], f.min, f.max));
    const dirty = FIELDS.some((f) => form[f.name] !== String(data.current[f.name]));

    const act = async (action: () => Promise<RetrievalSettings>, done: Key) => {
        setBusy(true);
        try {
            show(await action());
            setNotice({ ok: true, text: t(done) });
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setBusy(false);
    };

    return (
        <>
            <PageTitle title={t("general.title")} hint={t("general.hint")} />
            <Card>
                <div>
                    <h2 className="font-semibold">{t("general.retrieval")}</h2>
                    <p className="mt-1 text-[13px] text-muted-foreground">{t("general.retrievalHint")}</p>
                </div>
                {FIELDS.map((f) => {
                    const bad = !valid(form[f.name], f.min, f.max);
                    return (
                        <Field
                            key={f.name}
                            label={t(f.label)}
                            hint={`${t(f.hint)} ${t("general.default", { value: data.defaults[f.name] })}`}
                        >
                            <span className="w-32">
                                <input
                                    className={`${input} ${bad ? "!border-destructive" : ""}`}
                                    inputMode="numeric"
                                    value={form[f.name]}
                                    onChange={(e) => setForm({ ...form, [f.name]: e.target.value })}
                                />
                            </span>
                            {bad && (
                                <span className="text-[12px] text-destructive">{t("retention.range", { min: f.min, max: f.max })}</span>
                            )}
                        </Field>
                    );
                })}
                <div className="flex flex-wrap items-center gap-3">
                    <SaveButton
                        dirty={dirty}
                        valid={allValid}
                        busy={busy}
                        onSave={() =>
                            act(
                                () =>
                                    api.saveRetrievalSettings(
                                        Object.fromEntries(FIELDS.map((f) => [f.name, Number(form[f.name])])) as Retrieval,
                                    ),
                                "admin.saved",
                            )
                        }
                    />
                    <Button
                        variant="secondary"
                        disabled={busy || !data.saved}
                        onClick={() => act(api.resetRetrievalSettings, "general.resetDone")}
                    >
                        {t("general.reset")}
                    </Button>
                    <Notice notice={notice} />
                </div>
            </Card>
        </>
    );
}

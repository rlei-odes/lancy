"use client";

import { useEffect, useState } from "react";
import { api, Llm, LlmSettings, TestStep } from "@/lib/api";
import { Key, useI18n } from "@/lib/i18n";
import { Button, Card, errorText, Field, input, Notice, PageTitle, SaveButton, StepList } from "@/components/admin-ui";

type FieldName = keyof Llm;

/** Each setting with its text; the deployment's value goes into the hint. */
const FIELDS: { name: FieldName; label: Key; hint: Key }[] = [
    { name: "base_url", label: "llm.baseUrl", hint: "llm.baseUrlHint" },
    { name: "model", label: "llm.model", hint: "llm.modelHint" },
    { name: "thinking_levels", label: "llm.thinkingLevels", hint: "llm.thinkingLevelsHint" },
    { name: "reasoning_effort", label: "llm.reasoningEffort", hint: "llm.reasoningEffortHint" },
];

const levels = (l: Llm) =>
    l.thinking_levels
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean);

/** Field by field what would be refused (lancy.llm_settings.LLM); null when all can be saved. */
const problem = (l: Llm, name: FieldName) => {
    if (name === "base_url") return !/^https?:\/\/\S+$/.test(l.base_url);
    if (name === "model") return !l.model.trim();
    if (name === "reasoning_effort") return !!l.reasoning_effort && levels(l).length > 0 && !levels(l).includes(l.reasoning_effort);
    return false;
};

/** The LLM in use: endpoint, model and thinking settings over the deployment's, tried before they are saved. */
export default function LlmPage() {
    const { t } = useI18n();
    const [data, setData] = useState<LlmSettings | null>(null);
    const [form, setForm] = useState<Llm | null>(null);
    const [steps, setSteps] = useState<TestStep[] | null>(null);
    const [busy, setBusy] = useState(false); // saving or resetting
    const [checking, setChecking] = useState(false);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

    const show = (r: LlmSettings) => {
        setData(r);
        setForm({ ...r.current });
    };
    useEffect(() => {
        api.llmSettings()
            .then(show)
            .catch((e) => setNotice({ ok: false, text: errorText(e) }));
    }, []);

    if (!data || !form) return <Notice notice={notice} />;
    const allValid = FIELDS.every((f) => !problem(form, f.name));
    const dirty = FIELDS.some((f) => form[f.name] !== data.current[f.name]);

    const act = async (action: () => Promise<LlmSettings>, done: Key) => {
        setBusy(true);
        setNotice(null);
        try {
            show(await action());
            setNotice({ ok: true, text: t(done) });
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setBusy(false);
    };
    const check = async () => {
        setChecking(true);
        setSteps(null);
        setNotice(null);
        try {
            setSteps(await api.checkLlm(form));
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setChecking(false);
    };

    return (
        <>
            <PageTitle title={t("llm.title")} hint={t("llm.hint")} />
            <Card>
                {FIELDS.map((f) => (
                    <Field
                        key={f.name}
                        label={t(f.label)}
                        hint={`${t(f.hint)} ${t("general.default", { value: data.defaults[f.name] || "–" })}`}
                    >
                        <input
                            className={`${input} ${problem(form, f.name) ? "!border-destructive" : ""}`}
                            value={form[f.name]}
                            onChange={(e) => {
                                setForm({ ...form, [f.name]: e.target.value });
                                setSteps(null);
                            }}
                        />
                    </Field>
                ))}
                <p className="text-[13px] text-muted-foreground">
                    {t("llm.apiKey", { state: t(data.api_key_set ? "setup.set" : "setup.notSet") })}
                </p>
                <div className="flex flex-wrap items-center gap-3">
                    <Button variant="secondary" busy={checking} disabled={!allValid || busy} onClick={check} title={t("llm.checkHint")}>
                        {t("llm.check")}
                    </Button>
                    <SaveButton dirty={dirty} valid={allValid} busy={busy} onSave={() => act(() => api.saveLlm(form), "llm.saved")} />
                    <Button
                        variant="secondary"
                        disabled={busy || checking || !data.saved}
                        onClick={() => act(api.resetLlm, "general.resetDone")}
                    >
                        {t("general.reset")}
                    </Button>
                    <Notice notice={notice} />
                </div>
                {steps && <StepList steps={steps} />}
            </Card>
        </>
    );
}

"use client";

import { useCallback, useEffect, useState } from "react";
import { Moon, Sparkles } from "lucide-react";
import { api, NightWindowConfig, NightWindowStatus } from "@/lib/api";
import { formatDateTime } from "@/lib/dates";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Card, errorText, Field, input, Notice, PageTitle, SaveButton } from "@/components/admin-ui";
import { Select } from "@/components/select";

const chip = "rounded px-1.5 py-0.5 text-[12px] font-medium";

/** Schedule & overnight summarization settings shared across Document intake and Entity queues. */
export default function JobSettingsPage() {
    const { t } = useI18n();
    const [status, setStatus] = useState<NightWindowStatus | null>(null);
    const [form, setForm] = useState<NightWindowConfig | null>(null);
    const [saving, setSaving] = useState(false);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

    const load = useCallback(() => {
        api.nightWindow()
            .then((nw) => {
                setStatus(nw);
                setForm({
                    enabled: nw.enabled,
                    start: nw.start,
                    end: nw.end,
                    timezone: nw.timezone,
                    mode: nw.mode,
                    include_intake: !!nw.include_intake,
                    brief_language: nw.brief_language ?? "auto",
                });
            })
            .catch((e) => setNotice({ ok: false, text: errorText(e) }));
    }, []);

    useEffect(() => {
        load();
    }, [load]);

    const save = async () => {
        if (!form) return;
        setSaving(true);
        try {
            const nw = await api.setNightWindow(form);
            setStatus(nw);
            setForm({
                enabled: nw.enabled,
                start: nw.start,
                end: nw.end,
                timezone: nw.timezone,
                mode: nw.mode,
                include_intake: !!nw.include_intake,
                brief_language: nw.brief_language ?? "auto",
            });
            setNotice({ ok: true, text: t("entityQueue.saved") });
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setSaving(false);
    };

    if (!status || !form) return <Notice notice={notice} />;

    const dirty =
        form.enabled !== status.enabled ||
        form.start !== status.start ||
        form.end !== status.end ||
        form.timezone !== status.timezone ||
        form.mode !== status.mode ||
        form.include_intake !== !!status.include_intake ||
        form.brief_language !== (status.brief_language ?? "auto");

    return (
        <>
            <PageTitle title={t("jobSettings.title")} hint={t("jobSettings.hint")} />

            <Card>
                <div className="flex items-start justify-between gap-3">
                    <div>
                        <h2 className="flex items-center gap-2 font-semibold">
                            <Moon className="h-4 w-4 text-muted-foreground" />
                            {t("entityQueue.nightWindow")}
                        </h2>
                        <p className="mt-1 text-[13px] text-muted-foreground">{t("entityQueue.nightWindowHint")}</p>
                    </div>
                    <span
                        className={cn(
                            chip,
                            !status.enabled
                                ? "bg-muted text-muted-foreground"
                                : status.active_now
                                  ? "bg-primary/10 text-primary"
                                  : "bg-muted text-muted-foreground",
                        )}
                    >
                        {!status.enabled
                            ? t("entityQueue.windowOff")
                            : status.active_now
                              ? t("entityQueue.windowActive")
                              : t("entityQueue.windowNext", {
                                    time: status.next_start ? formatDateTime(status.next_start) : status.start,
                                })}
                    </span>
                </div>

                <label className="flex items-center gap-2 text-sm">
                    <input
                        type="checkbox"
                        className="h-4 w-4 accent-primary"
                        checked={form.enabled}
                        onChange={(e) => setForm({ ...form, enabled: e.target.checked })}
                    />
                    {t("entityQueue.nightWindowEnabled")}
                </label>

                <div className="grid gap-4 sm:grid-cols-3">
                    <Field label={t("entityQueue.nightWindowStart")}>
                        <input
                            type="time"
                            className={input}
                            value={form.start}
                            disabled={!form.enabled}
                            onChange={(e) => setForm({ ...form, start: e.target.value })}
                        />
                    </Field>
                    <Field label={t("entityQueue.nightWindowEnd")}>
                        <input
                            type="time"
                            className={input}
                            value={form.end}
                            disabled={!form.enabled}
                            onChange={(e) => setForm({ ...form, end: e.target.value })}
                        />
                    </Field>
                    <Field label={t("entityQueue.nightWindowTimezone")}>
                        <input
                            type="text"
                            className={input}
                            value={form.timezone}
                            disabled={!form.enabled}
                            onChange={(e) => setForm({ ...form, timezone: e.target.value })}
                        />
                    </Field>
                </div>

                <Field label={t("entityQueue.nightWindowMode")}>
                    <Select
                        label={t("entityQueue.nightWindowMode")}
                        value={form.mode}
                        disabled={!form.enabled}
                        onChange={(v) => setForm({ ...form, mode: v as NightWindowConfig["mode"] })}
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
                        checked={form.include_intake}
                        disabled={!form.enabled}
                        onChange={(e) => setForm({ ...form, include_intake: e.target.checked })}
                    />
                    <span className="flex flex-col gap-0.5">
                        <span>{t("entityQueue.nightWindowIncludeIntake")}</span>
                        <span className="text-[12px] text-muted-foreground">{t("entityQueue.nightWindowIncludeIntakeHint")}</span>
                    </span>
                </label>
            </Card>

            <Card>
                <div>
                    <h2 className="flex items-center gap-2 font-semibold">
                        <Sparkles className="h-4 w-4 text-primary" />
                        {t("jobSettings.briefsTitle")}
                    </h2>
                    <p className="mt-1 text-[13px] text-muted-foreground">{t("jobSettings.briefsHint")}</p>
                </div>
                <Field label={t("entityQueue.briefLanguage")} hint={t("entityQueue.briefLanguageHint")}>
                    <Select
                        className="w-72 max-w-full"
                        label={t("entityQueue.briefLanguage")}
                        value={form.brief_language}
                        onChange={(v) => setForm({ ...form, brief_language: v as NightWindowConfig["brief_language"] })}
                        options={[
                            { value: "auto", label: t("entityQueue.briefLang.auto") },
                            { value: "de", label: t("entityQueue.briefLang.de") },
                            { value: "en", label: t("entityQueue.briefLang.en") },
                            { value: "fr", label: t("entityQueue.briefLang.fr") },
                            { value: "it", label: t("entityQueue.briefLang.it") },
                        ]}
                    />
                </Field>
                <div className="flex flex-wrap items-center gap-3">
                    <SaveButton dirty={dirty} busy={saving} onSave={save} />
                    <Notice notice={notice} />
                </div>
            </Card>
        </>
    );
}

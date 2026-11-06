"use client";

import { useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronRight, Plus } from "lucide-react";
import { AdminKb, api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { Button, Card, errorText, Field, input, Notice, PageTitle, SaveButton } from "@/components/admin-ui";
import { GroupPicker } from "@/components/group-picker";

const KB_NAME = /^[a-z0-9][a-z0-9-]{0,62}$/;

/** One KB: title, the groups that read it, its reranker instruction. */
function KbCard({
    kb,
    defaultInstruction,
    open,
    onToggle,
    onSaved,
}: {
    kb: AdminKb;
    defaultInstruction: string;
    open: boolean;
    onToggle: () => void;
    onSaved: () => void;
}) {
    const { t } = useI18n();
    const [title, setTitle] = useState(kb.title);
    const [groups, setGroups] = useState(kb.groups);
    const [instruction, setInstruction] = useState(kb.rerank_instruction ?? "");
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
    const [busy, setBusy] = useState(false);

    const dirty =
        title.trim() !== kb.title ||
        (instruction.trim() || null) !== kb.rerank_instruction ||
        [...groups].sort().join("\n") !== [...kb.groups].sort().join("\n");

    const save = async () => {
        setBusy(true);
        try {
            await api.saveKb(kb.name, title.trim() || kb.name, instruction.trim() || null);
            await api.saveKbGroups(kb.name, groups);
            setNotice({ ok: true, text: t("admin.saved") });
            onSaved();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setBusy(false);
    };

    return (
        <div className="rounded-xl border border-border bg-card">
            <button type="button" onClick={onToggle} className="flex w-full items-center gap-3 px-5 py-3.5 text-left">
                {open ? <ChevronDown className="h-4 w-4 shrink-0" /> : <ChevronRight className="h-4 w-4 shrink-0" />}
                <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium">{kb.title}</span>
                    <span className="block truncate font-mono text-[12px] text-muted-foreground">{kb.name}</span>
                </span>
                <span className="shrink-0 text-[13px] text-muted-foreground">
                    {kb.groups.length === 0 ? t("admin.noGroups") : t("admin.groupCount", { count: kb.groups.length })}
                    {kb.rerank_instruction && ` · ${t("admin.ownInstruction")}`}
                </span>
            </button>
            {open && (
                <div className="flex flex-col gap-4 border-t border-border px-5 py-4">
                    <Field label={t("admin.kbTitle")}>
                        <input className={input} value={title} onChange={(e) => setTitle(e.target.value)} />
                    </Field>
                    <div className="flex flex-col gap-1">
                        <GroupPicker label={t("admin.groups")} value={groups} onChange={setGroups} />
                        <span className="text-[12px] text-muted-foreground">{t("admin.kbGroupsHint")}</span>
                    </div>
                    <Field label={t("admin.instruction")} hint={t("admin.instructionHint")}>
                        <textarea
                            className={input}
                            rows={3}
                            value={instruction}
                            placeholder={defaultInstruction}
                            onChange={(e) => setInstruction(e.target.value)}
                        />
                    </Field>
                    <div className="flex items-center gap-3">
                        <SaveButton dirty={dirty} busy={busy} onSave={save} />
                        <Notice notice={notice} />
                    </div>
                </div>
            )}
        </div>
    );
}

/** A new KB by name and title; readable by nobody until it has groups. */
function NewKb({ existing, onCreated }: { existing: string[]; onCreated: (name: string) => void }) {
    const { t } = useI18n();
    const [open, setOpen] = useState(false);
    const [name, setName] = useState("");
    const [title, setTitle] = useState("");
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
    const valid = KB_NAME.test(name) && !existing.includes(name);

    const create = async () => {
        try {
            await api.saveKb(name, title.trim() || name, null);
            setOpen(false);
            setName("");
            setTitle("");
            onCreated(name);
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
    };

    if (!open)
        return (
            <Button variant="secondary" className="flex w-fit items-center gap-2" onClick={() => setOpen(true)}>
                <Plus className="h-4 w-4" />
                {t("admin.newKb")}
            </Button>
        );
    return (
        <Card>
            <div className="grid grid-cols-2 gap-4">
                <Field label={t("admin.kbName")} hint={existing.includes(name) ? t("admin.kbExists") : t("admin.kbNameHint")}>
                    <input className={`${input} font-mono`} value={name} onChange={(e) => setName(e.target.value.toLowerCase())} />
                </Field>
                <Field label={t("admin.kbTitle")}>
                    <input className={input} value={title} onChange={(e) => setTitle(e.target.value)} />
                </Field>
            </div>
            <div className="flex items-center gap-3">
                <Button onClick={create} disabled={!valid}>
                    {t("admin.create")}
                </Button>
                <Button variant="secondary" onClick={() => setOpen(false)}>
                    {t("chat.cancel")}
                </Button>
                <Notice notice={notice} />
            </div>
        </Card>
    );
}

/** The KBs: who reads them, how their passages are ranked, who may push to them. */
export default function KbsPage() {
    const { t } = useI18n();
    const [kbs, setKbs] = useState<AdminKb[] | null>(null);
    const [defaultInstruction, setDefaultInstruction] = useState("");
    const [open, setOpen] = useState<string | null>(null);
    const [error, setError] = useState<string | null>(null);

    const load = useCallback(
        () =>
            Promise.all([api.adminKbs(), api.adminDefaults()])
                .then(([list, defaults]) => {
                    setKbs(list);
                    setDefaultInstruction(defaults.rerank_instruction);
                    setError(null);
                })
                .catch((e) => setError(errorText(e))),
        [],
    );
    useEffect(() => {
        load();
    }, [load]);

    return (
        <>
            <PageTitle title={t("admin.kbs")} hint={t("admin.kbsHint")} />
            <NewKb
                existing={kbs?.map((kb) => kb.name) ?? []}
                onCreated={(name) => {
                    load();
                    setOpen(name);
                }}
            />
            {error && <p className="text-sm text-destructive">{error}</p>}
            {kbs?.map((kb) => (
                <KbCard
                    key={kb.name}
                    kb={kb}
                    defaultInstruction={defaultInstruction}
                    open={open === kb.name}
                    onToggle={() => setOpen((o) => (o === kb.name ? null : kb.name))}
                    onSaved={load}
                />
            ))}
        </>
    );
}

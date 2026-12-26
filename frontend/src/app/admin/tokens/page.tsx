"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, Copy, Plus, Trash } from "lucide-react";
import { AdminKb, api, ApiToken } from "@/lib/api";
import { formatDate, formatDateTime } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Button, Card, errorText, Field, input, Notice, PageTitle } from "@/components/admin-ui";
import { MultiSelect } from "@/components/multi-select";

/** The routes behind each scope (lancy.tokens.SCOPES), as the API names them. */
const ROUTES: Record<string, string[]> = {
    "documents:write": [
        "PUT /kbs/{kb}/documents/{doc}/revisions/{rev}/versions/{ver}",
        "PATCH …/versions/{ver}",
        "DELETE …/versions/{ver}, /kbs/{kb}/documents/{doc}",
        "POST /jobs/{id}/cancel",
    ],
    "documents:read": ["GET /kbs/{kb}/documents", "GET /kbs/{kb}/indexed", "GET /kbs/{kb}/documents/{doc}/related", "GET /jobs/{id}"],
    "entities:write": [
        "PUT /entity-types/{type}",
        "PUT /entities/{type}/{key}, POST /entities/{type}/bulk, DELETE …",
        "POST /entity-events/bulk, DELETE /entity-events/{external_id}",
        "PUT /kbs/{kb}/entities/{type}/{key}/documents",
    ],
    "entities:read": ["GET /entity-types", "GET /entities/{type}, /entities/{type}/{key}", "GET /entity-events"],
    search: ["POST /retrieve"],
    answer: ["POST /answer"],
    stats: ["GET /kbs/{kb}/stats"],
    "chunks:read": ["GET /kbs/{kb}/chunks"],
    batch: ["POST /kbs/{kb}/analyze", "/batch/jobs …", "/batch/question-sets …"],
    openai: ["/v1/chat/completions"],
};

/** A new token: label, its KBs (all, present and future, or chosen), its endpoint scopes. */
function NewToken({ kbs, scopes, onCreated }: { kbs: AdminKb[]; scopes: { scope: string; available: boolean }[]; onCreated: () => void }) {
    const { t } = useI18n();
    const [open, setOpen] = useState(false);
    const [label, setLabel] = useState("");
    const [allKbs, setAllKbs] = useState(false);
    const [chosen, setChosen] = useState<string[]>([]);
    const [granted, setGranted] = useState<string[]>([]);
    const [created, setCreated] = useState<string | null>(null);
    const [copied, setCopied] = useState(false);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
    const valid = label.trim().length > 0 && (allKbs || chosen.length > 0) && granted.length > 0;

    const create = async () => {
        try {
            setCreated((await api.createToken({ label: label.trim(), all_kbs: allKbs, kbs: allKbs ? [] : chosen, scopes: granted })).token);
            setCopied(false);
            setLabel("");
            setChosen([]);
            setGranted([]);
            setAllKbs(false);
            setOpen(false);
            setNotice(null);
            onCreated();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
    };

    const toggle = (scope: string) => setGranted((g) => (g.includes(scope) ? g.filter((s) => s !== scope) : [...g, scope]));
    const copy = () =>
        navigator.clipboard
            .writeText(created ?? "")
            .then(() => setCopied(true))
            .catch(() => undefined);

    return (
        <>
            {created && (
                <div className="flex flex-col gap-2 rounded-xl border border-warning/40 bg-warning-background px-4 py-3 text-sm text-warning">
                    <span className="font-medium">{t("tokens.once")}</span>
                    <div className="flex items-center gap-2">
                        <code className="min-w-0 flex-1 break-all rounded bg-card px-2 py-1 font-mono text-[13px] text-foreground">
                            {created}
                        </code>
                        <Button variant="secondary" onClick={copy} aria-label={t("answer.copy")}>
                            {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                        </Button>
                    </div>
                    <span className="text-[12px]">{t("tokens.usage")}</span>
                    <code className="break-all rounded bg-card px-2 py-1 font-mono text-[12px] text-foreground">
                        curl -H &quot;Authorization: Bearer {created}&quot; {typeof window === "undefined" ? "" : window.location.origin}
                        /api/v1/kbs
                    </code>
                </div>
            )}
            {!open ? (
                <Button variant="secondary" className="w-fit" onClick={() => setOpen(true)}>
                    <Plus className="h-4 w-4" />
                    {t("tokens.new")}
                </Button>
            ) : (
                <Card>
                    <Field label={t("admin.tokenLabel")}>
                        <input
                            className={input}
                            value={label}
                            onChange={(e) => setLabel(e.target.value)}
                            placeholder={t("admin.tokenLabelHint")}
                            maxLength={100}
                        />
                    </Field>
                    <div className="flex flex-col gap-2 text-sm">
                        <span className="font-medium">{t("admin.kbs")}</span>
                        {[
                            { all: true, title: "tokens.allKbs", hint: "tokens.allKbsHint" },
                            { all: false, title: "tokens.someKbs", hint: "tokens.someKbsHint" },
                        ].map((o) => (
                            <label key={o.title} className="flex items-start gap-2">
                                <input
                                    type="radio"
                                    name="kb-scope"
                                    className="mt-1"
                                    checked={allKbs === o.all}
                                    onChange={() => setAllKbs(o.all)}
                                />
                                <span>
                                    <span className="block">{t(o.title as Key)}</span>
                                    <span className="block text-[12px] text-muted-foreground">{t(o.hint as Key)}</span>
                                </span>
                            </label>
                        ))}
                        {!allKbs && (
                            <MultiSelect
                                value={chosen}
                                onChange={setChosen}
                                options={kbs.map((kb) => ({ value: kb.name, label: kb.title }))}
                                label={t("tokens.chosenKbs")}
                                placeholder={t("tokens.kbSearch")}
                            />
                        )}
                    </div>
                    <div className="flex flex-col gap-2 text-sm">
                        <span className="font-medium">{t("tokens.scopes")}</span>
                        {scopes.map(({ scope, available }) => (
                            <label key={scope} className="flex items-start gap-2 rounded-lg border border-border px-3 py-2">
                                <input type="checkbox" className="mt-1" checked={granted.includes(scope)} onChange={() => toggle(scope)} />
                                <span className="min-w-0 flex-1">
                                    <span className="flex flex-wrap items-center gap-2">
                                        <span className="font-mono text-[13px] font-medium">{scope}</span>
                                        {!available && (
                                            <span className="rounded-full bg-muted px-2 text-[11px] text-muted-foreground">
                                                {t("tokens.planned")}
                                            </span>
                                        )}
                                    </span>
                                    <span className="block text-[13px] text-muted-foreground">{t(`scope.${scope}` as Key)}</span>
                                    <span className="block font-mono text-[11px] text-muted-foreground">
                                        {(ROUTES[scope] ?? []).join(" · ")}
                                    </span>
                                </span>
                            </label>
                        ))}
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
            )}
        </>
    );
}

/** API tokens for scripts and systems: each reaches its KBs and its endpoints only. */
export default function TokensPage() {
    const { t } = useI18n();
    const [tokens, setTokens] = useState<ApiToken[] | null>(null);
    const [kbs, setKbs] = useState<AdminKb[]>([]);
    const [scopes, setScopes] = useState<{ scope: string; available: boolean }[]>([]);
    const [confirm, setConfirm] = useState<string | null>(null);
    const [error, setError] = useState<string | null>(null);

    const load = useCallback(
        () =>
            Promise.all([api.tokens(), api.adminKbs(), api.tokenScopes()])
                .then(([list, kbList, scopeList]) => {
                    setTokens(list);
                    setKbs(kbList);
                    setScopes(scopeList);
                    setError(null);
                })
                .catch((e) => setError(errorText(e))),
        [],
    );
    useEffect(() => {
        load();
    }, [load]);

    const remove = (id: string) =>
        api
            .deleteToken(id)
            .then(() => {
                setConfirm(null);
                return load();
            })
            .catch((e) => setError(errorText(e)));

    const title = (name: string) => kbs.find((kb) => kb.name === name)?.title ?? name;

    return (
        <>
            <PageTitle title={t("tokens.title")} hint={t("tokens.hint")} />
            <NewToken kbs={kbs} scopes={scopes} onCreated={load} />
            {error && <p className="text-sm text-destructive">{error}</p>}
            {tokens && tokens.length === 0 && <p className="text-sm text-muted-foreground">{t("tokens.none")}</p>}
            {tokens && tokens.length > 0 && (
                <ul className="flex flex-col divide-y divide-border rounded-xl border border-border bg-card">
                    {tokens.map((token) => (
                        <li key={token.id} className="flex items-start gap-3 px-4 py-3">
                            <div className="flex min-w-0 flex-1 flex-col gap-1.5">
                                <span className="font-medium">{token.label}</span>
                                <div className="flex flex-wrap gap-1.5">
                                    {token.all_kbs ? (
                                        <span className="rounded-md bg-warning-background px-2 py-0.5 text-[12px] font-medium text-warning">
                                            {t("tokens.allKbs")}
                                        </span>
                                    ) : (
                                        token.kbs.map((kb) => (
                                            <span key={kb} className="rounded-md bg-muted px-2 py-0.5 text-[12px]">
                                                {title(kb)}
                                            </span>
                                        ))
                                    )}
                                </div>
                                <div className="flex flex-wrap gap-1.5">
                                    {token.scopes.map((s) => (
                                        <span
                                            key={s}
                                            className={cn(
                                                "rounded-md px-2 py-0.5 font-mono text-[12px]",
                                                scopes.find((x) => x.scope === s)?.available === false
                                                    ? "bg-muted text-muted-foreground"
                                                    : "bg-primary/10 text-primary",
                                            )}
                                        >
                                            {s}
                                        </span>
                                    ))}
                                </div>
                                <span className="text-[12px] text-muted-foreground">
                                    {t("tokens.created", { when: formatDate(token.created_at) })} ·{" "}
                                    {token.last_used_at
                                        ? t("tokens.lastUsed", { when: formatDateTime(token.last_used_at) })
                                        : t("tokens.neverUsed")}
                                </span>
                            </div>
                            {confirm === token.id ? (
                                <div className="flex shrink-0 gap-2">
                                    <Button variant="danger" onClick={() => remove(token.id)}>
                                        {t("tokens.revoke")}
                                    </Button>
                                    <Button variant="secondary" onClick={() => setConfirm(null)}>
                                        {t("chat.cancel")}
                                    </Button>
                                </div>
                            ) : (
                                <button
                                    type="button"
                                    aria-label={t("tokens.revoke")}
                                    onClick={() => setConfirm(token.id)}
                                    className="shrink-0 rounded-md p-1.5 text-muted-foreground hover:bg-muted hover:text-destructive"
                                >
                                    <Trash className="h-4 w-4" />
                                </button>
                            )}
                        </li>
                    ))}
                </ul>
            )}
        </>
    );
}

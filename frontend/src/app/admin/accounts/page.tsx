"use client";

import { useCallback, useEffect, useState } from "react";
import { Plus } from "lucide-react";
import { Account, api } from "@/lib/api";
import { formatDateTime } from "@/lib/dates";
import { Key, useI18n } from "@/lib/i18n";
import { slugifyId } from "@/lib/slug";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/cn";
import { Button, Card, errorText, Field, input, Notice, PageTitle, SaveButton } from "@/components/admin-ui";
import { GroupPicker } from "@/components/group-picker";

const SOURCE_LABELS: Record<Account["source"], Key> = {
    ldap: "admin.sourceLdap",
    local: "admin.sourceLocal",
    oidc: "admin.sourceOidc",
};

function Badge({ children, tone = "muted" }: { children: string; tone?: "muted" | "primary" | "warning" }) {
    return (
        <span
            className={cn(
                "rounded-full px-2 py-0.5 text-[12px] font-medium",
                tone === "muted" && "bg-muted text-muted-foreground",
                tone === "primary" && "bg-primary/10 text-primary",
                tone === "warning" && "bg-warning-background text-warning",
            )}
        >
            {children}
        </span>
    );
}

/** One account: who, from where, its groups and last login; disable or enable it, and a local account's groups and
 *  password. */
function AccountRow({ account, self, onChanged }: { account: Account; self: boolean; onChanged: () => void }) {
    const { t } = useI18n();
    const [editing, setEditing] = useState(false);
    const [groups, setGroups] = useState(account.groups);
    const [settingPassword, setSettingPassword] = useState(false);
    const [password, setPassword] = useState("");
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

    const savePassword = async () => {
        try {
            await api.setAccountPassword(account.id, password);
            setPassword("");
            setSettingPassword(false);
            setNotice({ ok: true, text: t("admin.passwordSet") });
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
    };

    const act = async (action: () => Promise<unknown>) => {
        try {
            await action();
            setNotice(null);
            setEditing(false);
            onChanged();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
    };

    return (
        <li className="flex flex-col gap-3 px-4 py-3">
            <div className="flex items-start gap-3">
                <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{account.display_name || account.username}</span>
                        <span className="font-mono text-[13px] text-muted-foreground">{account.username}</span>
                        <Badge>{t(SOURCE_LABELS[account.source])}</Badge>
                        {account.is_admin && <Badge tone="primary">{t("admin.isAdmin")}</Badge>}
                        {account.disabled && <Badge tone="warning">{t("admin.disabled")}</Badge>}
                    </div>
                    {account.groups.length === 0 ? (
                        <div className="mt-1 text-[12px] text-muted-foreground">{t("admin.noGroups")}</div>
                    ) : (
                        <details className="mt-1 text-[12px] text-muted-foreground">
                            <summary className="cursor-pointer">{t("admin.groupCount", { count: account.groups.length })}</summary>
                            <ul className="mt-1 flex flex-col gap-0.5 break-all font-mono">
                                {account.groups.map((g) => (
                                    <li key={g}>{g}</li>
                                ))}
                            </ul>
                        </details>
                    )}
                    <div className="mt-0.5 text-[12px] text-muted-foreground">
                        {account.last_login_at
                            ? t("admin.lastLogin", { when: formatDateTime(account.last_login_at) })
                            : t("admin.neverLoggedIn")}
                    </div>
                </div>
                <div className="flex shrink-0 gap-2">
                    {account.source === "local" && !editing && (
                        <Button variant="secondary" onClick={() => setEditing(true)}>
                            {t("admin.editGroups")}
                        </Button>
                    )}
                    {account.source === "local" && !settingPassword && (
                        <Button variant="secondary" onClick={() => setSettingPassword(true)}>
                            {t("admin.password")}
                        </Button>
                    )}
                    {!self && (
                        <Button
                            variant={account.disabled ? "secondary" : "danger"}
                            onClick={() => act(() => api.setAccountDisabled(account.id, !account.disabled))}
                        >
                            {t(account.disabled ? "admin.enable" : "admin.disable")}
                        </Button>
                    )}
                </div>
            </div>
            {editing && (
                <div className="flex flex-col gap-2">
                    <GroupPicker label={t("admin.groups")} value={groups} onChange={setGroups} />
                    <div className="flex gap-2">
                        <SaveButton
                            dirty={[...groups].sort().join("\n") !== [...account.groups].sort().join("\n")}
                            onSave={() => act(() => api.saveAccountGroups(account.id, groups))}
                        />
                        <Button variant="secondary" onClick={() => setEditing(false)}>
                            {t("chat.cancel")}
                        </Button>
                    </div>
                </div>
            )}
            {settingPassword && (
                <div className="flex flex-col gap-2">
                    <Field label={t("admin.newPassword")} hint={t("admin.newPasswordHint")}>
                        <input
                            type="password"
                            autoComplete="new-password"
                            className={input}
                            value={password}
                            onChange={(e) => setPassword(e.target.value)}
                        />
                    </Field>
                    <div className="flex gap-2">
                        <SaveButton dirty={password.length > 0} valid={password.length >= 12} onSave={savePassword} />
                        <Button
                            variant="secondary"
                            onClick={() => {
                                setSettingPassword(false);
                                setPassword("");
                            }}
                        >
                            {t("chat.cancel")}
                        </Button>
                    </div>
                </div>
            )}
            <Notice notice={notice} />
        </li>
    );
}

/** A local account: for development and the eval; it logs in only with LOCAL_LOGIN. */
function NewAccount({ onCreated }: { onCreated: () => void }) {
    const { t } = useI18n();
    const empty = { username: "", display_name: "", password: "", groups: [] as string[], is_admin: false };
    const [open, setOpen] = useState(false);
    const [form, setForm] = useState(empty);
    const [usernameTouched, setUsernameTouched] = useState(false);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);

    const create = async () => {
        try {
            await api.createAccount(form);
            setForm(empty);
            setUsernameTouched(false);
            setOpen(false);
            setNotice(null);
            onCreated();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
    };

    if (!open)
        return (
            <Button variant="secondary" className="w-fit" onClick={() => setOpen(true)}>
                <Plus className="h-4 w-4" />
                {t("admin.newAccount")}
            </Button>
        );
    return (
        <Card>
            <p className="text-sm text-muted-foreground">{t("admin.localHint")}</p>
            <div className="grid gap-4 sm:grid-cols-2">
                <Field label={t("admin.displayName")}>
                    <input
                        className={input}
                        value={form.display_name}
                        onChange={(e) => {
                            const nextName = e.target.value;
                            setForm((f) => ({
                                ...f,
                                display_name: nextName,
                                username: usernameTouched ? f.username : slugifyId(nextName),
                            }));
                        }}
                    />
                </Field>
                <Field label={t("login.username")}>
                    <input
                        className={`${input} font-mono`}
                        value={form.username}
                        onChange={(e) => {
                            const next = e.target.value;
                            setForm((f) => ({ ...f, username: next }));
                            setUsernameTouched(next.length > 0);
                        }}
                    />
                </Field>
                <Field label={t("login.password")}>
                    <input
                        type="password"
                        autoComplete="new-password"
                        className={input}
                        value={form.password}
                        onChange={(e) => setForm({ ...form, password: e.target.value })}
                    />
                </Field>
            </div>
            <GroupPicker label={t("admin.groups")} value={form.groups} onChange={(groups) => setForm({ ...form, groups })} />
            <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={form.is_admin} onChange={(e) => setForm({ ...form, is_admin: e.target.checked })} />
                {t("admin.isAdmin")}
            </label>
            <div className="flex items-center gap-3">
                <Button onClick={create} disabled={!form.username.trim() || !form.password}>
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

/** Every account: directory users as of their last login, and local accounts. */
export default function AccountsPage() {
    const { t } = useI18n();
    const { me } = useSession();
    const [accounts, setAccounts] = useState<Account[] | null>(null);
    const [error, setError] = useState<string | null>(null);

    const load = useCallback(
        () =>
            api
                .accounts()
                .then((list) => {
                    setAccounts(list);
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
            <PageTitle title={t("admin.accounts")} hint={t("admin.accountsHint")} />
            <NewAccount onCreated={load} />
            {error && <p className="text-sm text-destructive">{error}</p>}
            {accounts && (
                <ul className="flex flex-col divide-y divide-border rounded-xl border border-border bg-card">
                    {accounts.map((a) => (
                        <AccountRow key={a.id} account={a} self={a.id === me?.id} onChanged={load} />
                    ))}
                </ul>
            )}
        </>
    );
}

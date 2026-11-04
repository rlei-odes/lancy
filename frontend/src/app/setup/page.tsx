"use client";

import { ReactNode, useEffect, useState } from "react";
import { CheckCircle2, Circle, XCircle } from "lucide-react";
import { api, Directory, DirectoryOut, TestStep } from "@/lib/api";
import { Key, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { UserMenu } from "@/components/user-menu";

const input = "w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary";

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
    return (
        <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">{label}</span>
            {children}
            {hint && <span className="text-[12px] text-muted-foreground">{hint}</span>}
        </label>
    );
}

function StepRow({ step }: { step: TestStep }) {
    const { t } = useI18n();
    const icon =
        step.ok === true ? (
            <CheckCircle2 className="h-4 w-4 text-primary" />
        ) : step.ok === false ? (
            <XCircle className="h-4 w-4 text-destructive" />
        ) : (
            <Circle className="h-4 w-4 text-muted-foreground" />
        );
    return (
        <li className="flex items-start gap-2 text-sm">
            <span className="mt-0.5 shrink-0">{icon}</span>
            <span className="w-36 shrink-0 font-medium">{t(`step.${step.step}` as Key)}</span>
            <span className="min-w-0 flex-1 break-words text-muted-foreground">{step.detail}</span>
        </li>
    );
}

export default function SetupPage() {
    const { t } = useI18n();
    const { me, logout } = useSession();
    const [saved, setSaved] = useState<DirectoryOut | null>(null);
    const [form, setForm] = useState<Directory | null>(null);
    const [testUser, setTestUser] = useState("");
    const [testPassword, setTestPassword] = useState("");
    const [steps, setSteps] = useState<TestStep[] | null>(null);
    const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
    const [busy, setBusy] = useState(false);

    useEffect(() => {
        if (!me?.is_admin) return;
        api.directory()
            .then((d) => {
                setSaved(d);
                const { search_bind_password_set: _set, local_login: _local, ...settings } = d;
                setForm(settings);
            })
            .catch((e) => setMessage({ ok: false, text: e instanceof Error ? e.message : String(e) }));
    }, [me]);

    if (!me) return null;

    const set = <K extends keyof Directory>(key: K, value: Directory[K]) => setForm((f) => (f ? { ...f, [key]: value } : f));
    const text = (key: "url" | "search_bind_dn" | "ca_pem" | "admin_group") => (e: { target: { value: string } }) =>
        set(key, e.target.value || null);

    const test = async () => {
        if (!form) return;
        setBusy(true);
        setMessage(null);
        try {
            setSteps(await api.testDirectory(form, testUser, testPassword));
        } catch (e) {
            setMessage({ ok: false, text: e instanceof Error ? e.message : String(e) });
        }
        setBusy(false);
    };

    const save = async () => {
        if (!form) return;
        setBusy(true);
        try {
            setSaved(await api.saveDirectory(form));
            setMessage({ ok: true, text: t("setup.saved") });
        } catch (e) {
            setMessage({ ok: false, text: e instanceof Error ? e.message : String(e) });
        }
        setBusy(false);
    };

    return (
        <main className="flex h-dvh w-full overflow-hidden text-[15px]">
            <nav className="flex w-[264px] shrink-0 flex-col gap-3 border-r border-border bg-muted/40 p-3">
                <div className="flex items-center gap-2 px-2 py-1">
                    <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary text-sm font-semibold text-primary-foreground">L</span>
                    <span className="font-semibold">{t("setup.title")}</span>
                </div>
                <div className="flex-1" />
                <UserMenu me={me} onLogout={logout} here="setup" />
            </nav>
            <section className="flex-1 overflow-y-auto px-6 py-8">
                <div className="mx-auto flex max-w-[720px] flex-col gap-6">
                    {message && !form && <p className="text-sm text-destructive">{message.text}</p>}
                    {!me.is_admin ? (
                        <p className="text-muted-foreground">{t("setup.adminsOnly")}</p>
                    ) : (
                        form &&
                        saved && (
                            <>
                                <div>
                                    <h1 className="text-xl font-semibold">{t("setup.directory")}</h1>
                                    <p className="mt-1 text-sm text-muted-foreground">{t("setup.directoryHint")}</p>
                                    <p className="mt-1 text-sm text-muted-foreground">
                                        {t("setup.localLogin", { state: t(saved.local_login ? "setup.on" : "setup.off") })}
                                    </p>
                                </div>
                                <div className="flex flex-col gap-4 rounded-xl border border-border bg-card p-5">
                                    <Field label={t("setup.url")}>
                                        <input className={input} value={form.url ?? ""} onChange={text("url")} placeholder="ldaps://dc.corp.example:636" />
                                    </Field>
                                    <Field label={t("setup.bindTemplate")} hint={t("setup.bindTemplateHint")}>
                                        <input className={input} value={form.bind_template} onChange={(e) => set("bind_template", e.target.value)} />
                                    </Field>
                                    <Field label={t("setup.baseDn")}>
                                        <input className={input} value={form.base_dn} onChange={(e) => set("base_dn", e.target.value)} placeholder="dc=corp,dc=example" />
                                    </Field>
                                    <div className="grid grid-cols-2 gap-4">
                                        <Field label={t("setup.userAttribute")}>
                                            <input className={input} value={form.user_attribute} onChange={(e) => set("user_attribute", e.target.value)} />
                                        </Field>
                                        <Field label={t("setup.displayNameAttribute")}>
                                            <input
                                                className={input}
                                                value={form.display_name_attribute}
                                                onChange={(e) => set("display_name_attribute", e.target.value)}
                                            />
                                        </Field>
                                    </div>
                                    <Field
                                        label={t("setup.searchBindDn")}
                                        hint={t("setup.searchBindPassword", { state: t(saved.search_bind_password_set ? "setup.set" : "setup.notSet") })}
                                    >
                                        <input className={input} value={form.search_bind_dn ?? ""} onChange={text("search_bind_dn")} />
                                    </Field>
                                    <Field label={t("setup.adminGroup")}>
                                        <input className={input} value={form.admin_group ?? ""} onChange={text("admin_group")} placeholder="CN=Lancy-Admins,OU=Groups,DC=corp,DC=example" />
                                    </Field>
                                    <Field label={t("setup.caPem")} hint={t("setup.caPemHint")}>
                                        <textarea
                                            rows={4}
                                            className={`${input} font-mono text-[12px]`}
                                            value={form.ca_pem ?? ""}
                                            onChange={text("ca_pem")}
                                            placeholder="-----BEGIN CERTIFICATE-----"
                                        />
                                    </Field>
                                    <div className="w-40">
                                        <Field label={t("setup.timeout")}>
                                            <input
                                                type="number"
                                                min={1}
                                                max={120}
                                                className={input}
                                                value={form.timeout_s}
                                                onChange={(e) => set("timeout_s", Number(e.target.value) || 10)}
                                            />
                                        </Field>
                                    </div>
                                </div>

                                <div className="flex flex-col gap-4 rounded-xl border border-border bg-card p-5">
                                    <div className="grid grid-cols-2 gap-4">
                                        <Field label={t("setup.testUser")}>
                                            <input className={input} autoComplete="off" value={testUser} onChange={(e) => setTestUser(e.target.value)} />
                                        </Field>
                                        <Field label={t("setup.testPassword")}>
                                            <input
                                                type="password"
                                                autoComplete="off"
                                                className={input}
                                                value={testPassword}
                                                onChange={(e) => setTestPassword(e.target.value)}
                                            />
                                        </Field>
                                    </div>
                                    {steps && (
                                        <ol className="flex flex-col gap-2">
                                            {steps.map((s) => (
                                                <StepRow key={s.step} step={s} />
                                            ))}
                                        </ol>
                                    )}
                                    <div className="flex items-center gap-3">
                                        <button
                                            type="button"
                                            onClick={test}
                                            disabled={busy || !testUser || !testPassword}
                                            className="rounded-lg border border-border px-4 py-2 text-sm font-medium hover:bg-muted disabled:opacity-50"
                                        >
                                            {t("setup.test")}
                                        </button>
                                        <button
                                            type="button"
                                            onClick={save}
                                            disabled={busy}
                                            className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50"
                                        >
                                            {t("setup.save")}
                                        </button>
                                        {message && <span className={message.ok ? "text-sm text-primary" : "text-sm text-destructive"}>{message.text}</span>}
                                    </div>
                                </div>
                            </>
                        )
                    )}
                </div>
            </section>
        </main>
    );
}

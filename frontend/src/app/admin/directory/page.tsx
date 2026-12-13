"use client";

import { ReactNode, useEffect, useState } from "react";
import { ExternalLink, KeyRound, ShieldCheck } from "lucide-react";
import { api, Directory, DirectoryOut, TestStep } from "@/lib/api";
import { Key, useI18n } from "@/lib/i18n";
import { cn } from "@/lib/cn";
import { Button, Card, errorText, input, Notice, PageTitle, SaveButton, StepList } from "@/components/admin-ui";

type Problems = Partial<Record<keyof Directory, Key>>;

const DN = /^[A-Za-z][\w-]*=[^,=]+(,\s*[A-Za-z][\w-]*=[^,=]+)*$/;

/** What keeps the form from working, by field, as the backend checks it
 *  (lancy.directory.Directory.problems); only the chosen method's fields. */
function problems(d: Directory): Problems {
    const out: Problems = {};
    if (d.method === "ldap") {
        if (!d.url || !/^ldaps:\/\/[^\s/:]+(:\d{1,5})?\/?$/.test(d.url)) out.url = "directory.err.url";
        if (!d.bind_template.includes("{username}")) out.bind_template = "directory.err.bindTemplate";
        if (!DN.test(d.base_dn)) out.base_dn = "directory.err.dn";
        if (!d.user_attribute.trim()) out.user_attribute = "directory.err.empty";
        if (!d.display_name_attribute.trim()) out.display_name_attribute = "directory.err.empty";
        if (d.search_bind_dn && !DN.test(d.search_bind_dn)) out.search_bind_dn = "directory.err.dn";
        if (d.admin_group && !DN.test(d.admin_group)) out.admin_group = "directory.err.dn";
        if (d.oidc_ca_pem && !d.oidc_ca_pem.includes("-----BEGIN CERTIFICATE-----")) out.oidc_ca_pem = "directory.err.pem";
    } else {
        if (!d.oidc_issuer || !/^https:\/\/[^\s/]+(\/\S*)?$/.test(d.oidc_issuer)) out.oidc_issuer = "directory.err.issuer";
        if (!d.oidc_client_id.trim()) out.oidc_client_id = "directory.err.empty";
        if (!d.oidc_scopes.split(/\s+/).includes("openid")) out.oidc_scopes = "directory.err.scopes";
        if (!d.oidc_username_claim.trim()) out.oidc_username_claim = "directory.err.empty";
        if (!d.oidc_display_name_claim.trim()) out.oidc_display_name_claim = "directory.err.empty";
        if (!d.oidc_groups_claim.trim()) out.oidc_groups_claim = "directory.err.empty";
        if (!d.public_url || !/^(https:\/\/[^\s/]+|http:\/\/localhost(:\d+)?)\/?$/.test(d.public_url))
            out.public_url = "directory.err.publicUrl";
    }
    if (d.ca_pem && !d.ca_pem.includes("-----BEGIN CERTIFICATE-----")) out.ca_pem = "directory.err.pem";
    return out;
}

function Field({
    label,
    hint,
    error,
    optional,
    children,
}: {
    label: string;
    hint?: string;
    error?: Key;
    optional?: boolean;
    children: ReactNode;
}) {
    const { t } = useI18n();
    return (
        <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium">
                {label}
                {optional && <span className="ml-1.5 font-normal text-muted-foreground">({t("directory.optional")})</span>}
            </span>
            {children}
            {error ? (
                <span className="text-[12px] text-destructive">{t(error)}</span>
            ) : (
                hint && <span className="text-[12px] text-muted-foreground">{hint}</span>
            )}
        </label>
    );
}

/** The settings of a saved state, without what only describes it. */
function settingsOf(d: DirectoryOut): Directory {
    const { search_bind_password_set: _a, oidc_client_secret_set: _b, local_login: _c, redirect_uri: _d, ...settings } = d;
    return settings;
}

/** A numbered step of the page. */
function Stage({ n, title, hint, children }: { n: number; title: string; hint?: string; children: ReactNode }) {
    return (
        <Card>
            <div className="flex items-start gap-3">
                <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-primary text-[13px] font-semibold text-primary-foreground">
                    {n}
                </span>
                <div>
                    <h2 className="font-semibold">{title}</h2>
                    {hint && <p className="mt-0.5 text-sm text-muted-foreground">{hint}</p>}
                </div>
            </div>
            {children}
        </Card>
    );
}

/** How users log in: the method, its settings checked as they are typed, a
 *  check of the settings without any user, an optional test login, save. */
export default function DirectoryPage() {
    const { t } = useI18n();
    const [saved, setSaved] = useState<DirectoryOut | null>(null);
    const [form, setForm] = useState<Directory | null>(null);
    const [checked, setChecked] = useState<TestStep[] | null>(null);
    const [tried, setTried] = useState<TestStep[] | null>(null);
    const [testUser, setTestUser] = useState("");
    const [testPassword, setTestPassword] = useState("");
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
    const [busy, setBusy] = useState(false);

    useEffect(() => {
        api.directory()
            .then((d) => {
                setSaved(d);
                setForm(settingsOf(d));
            })
            .catch((e) => setNotice({ ok: false, text: errorText(e) }));
    }, []);

    // The OIDC test login reports from its window (/admin/oidc-test).
    useEffect(() => {
        const onMessage = (e: MessageEvent) => {
            if (e.origin !== window.location.origin || typeof e.data?.oidcTest !== "string") return;
            api.oidcTestResult(e.data.oidcTest)
                .then((r) => setTried(r.steps))
                .catch((err) => setTried([{ step: "provider", ok: false, detail: errorText(err) }]));
        };
        window.addEventListener("message", onMessage);
        return () => window.removeEventListener("message", onMessage);
    }, []);

    if (!form || !saved) return notice ? <p className="text-sm text-destructive">{notice.text}</p> : null;

    const errors = problems(form);
    const valid = Object.keys(errors).length === 0;
    const dirty = JSON.stringify(form) !== JSON.stringify(settingsOf(saved));
    const set = <K extends keyof Directory>(key: K, value: Directory[K]) => {
        setForm({ ...form, [key]: value });
        setChecked(null);
        setTried(null);
    };
    const text = (key: keyof Directory, nullable = false) => ({
        className: cn(input, errors[key] && "border-destructive"),
        value: (form[key] as string | null) ?? "",
        onChange: (e: { target: { value: string } }) => set(key, (nullable ? e.target.value.trim() || null : e.target.value) as never),
    });
    const redirectUri = `${(form.public_url ?? "").replace(/\/$/, "")}/api/v1/auth/oidc/callback`;

    const run = async (action: () => Promise<void>) => {
        setBusy(true);
        setNotice(null);
        try {
            await action();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setBusy(false);
    };

    const tryLogin = () =>
        run(async () => {
            if (form.method === "ldap") {
                setTried(await api.testDirectory(form, testUser, testPassword));
                return;
            }
            const { url } = await api.startOidcTest(form);
            setTried(null);
            window.open(url, "lancy-oidc-test", "width=520,height=720");
        });

    const methods = [
        { id: "ldap", icon: KeyRound, title: "directory.ldap", hint: "directory.ldapHint" },
        { id: "oidc", icon: ShieldCheck, title: "directory.oidc", hint: "directory.oidcHint" },
    ] as const;

    return (
        <>
            <PageTitle title={t("directory.title")} hint={t("directory.hint")} />

            <Stage n={1} title={t("directory.method")}>
                <div className="grid grid-cols-2 gap-3">
                    {methods.map(({ id, icon: Icon, title, hint }) => (
                        <button
                            key={id}
                            type="button"
                            onClick={() => set("method", id)}
                            aria-pressed={form.method === id}
                            className={cn(
                                "flex items-start gap-3 rounded-lg border p-3 text-left",
                                form.method === id ? "border-primary bg-primary/5" : "border-border hover:bg-muted",
                            )}
                        >
                            <Icon
                                className={cn("mt-0.5 h-5 w-5 shrink-0", form.method === id ? "text-primary" : "text-muted-foreground")}
                            />
                            <span>
                                <span className="block text-sm font-medium">{t(title)}</span>
                                <span className="block text-[12px] text-muted-foreground">{t(hint)}</span>
                            </span>
                        </button>
                    ))}
                </div>
                <p className="text-[12px] text-muted-foreground">
                    {t("setup.localLogin", { state: t(saved.local_login ? "setup.on" : "setup.off") })}
                </p>
            </Stage>

            <Stage n={2} title={t("directory.settings")} hint={t("directory.settingsHint")}>
                {form.method === "ldap" ? (
                    <>
                        <Field label={t("setup.url")} error={errors.url} hint={t("directory.urlHint")}>
                            <input {...text("url", true)} placeholder="ldaps://dc.corp.example:636" />
                        </Field>
                        <Field label={t("setup.bindTemplate")} error={errors.bind_template} hint={t("setup.bindTemplateHint")}>
                            <input {...text("bind_template")} />
                        </Field>
                        <Field label={t("setup.baseDn")} error={errors.base_dn} hint={t("directory.baseDnHint")}>
                            <input {...text("base_dn")} placeholder="dc=corp,dc=example" />
                        </Field>
                        <div className="grid grid-cols-2 gap-4">
                            <Field label={t("setup.userAttribute")} error={errors.user_attribute} hint={t("directory.userAttributeHint")}>
                                <input {...text("user_attribute")} />
                            </Field>
                            <Field
                                label={t("setup.displayNameAttribute")}
                                error={errors.display_name_attribute}
                                hint={t("directory.displayNameHint")}
                            >
                                <input {...text("display_name_attribute")} />
                            </Field>
                        </div>
                        <Field
                            label={t("directory.lookupAccount")}
                            optional
                            error={errors.search_bind_dn}
                            hint={`${t("directory.lookupHint")} ${t("setup.searchBindPassword", { state: t(saved.search_bind_password_set ? "setup.set" : "setup.notSet") })}`}
                        >
                            <input {...text("search_bind_dn", true)} placeholder="cn=lancy,ou=service,dc=corp,dc=example" />
                        </Field>
                        <Field
                            label={t("directory.adminGroup")}
                            optional
                            error={errors.admin_group}
                            hint={t("directory.adminGroupLdapHint")}
                        >
                            <input {...text("admin_group", true)} placeholder="cn=lancy-admins,ou=groups,dc=corp,dc=example" />
                        </Field>
                        <Field label={t("setup.caPem")} optional error={errors.ca_pem} hint={t("setup.caPemHint")}>
                            <textarea
                                {...text("ca_pem", true)}
                                rows={3}
                                className={cn(input, "font-mono text-[12px]", errors.ca_pem && "border-destructive")}
                            />
                        </Field>
                    </>
                ) : (
                    <>
                        <Field label={t("directory.issuer")} error={errors.oidc_issuer} hint={t("directory.issuerHint")}>
                            <input {...text("oidc_issuer", true)} placeholder="https://idp.corp.example/realms/corp" />
                        </Field>
                        <Field
                            label={t("directory.clientId")}
                            error={errors.oidc_client_id}
                            hint={t("directory.clientSecret", { state: t(saved.oidc_client_secret_set ? "setup.set" : "setup.notSet") })}
                        >
                            <input {...text("oidc_client_id")} placeholder="lancy" />
                        </Field>
                        <Field
                            label={t("directory.publicUrl")}
                            error={errors.public_url}
                            hint={t("directory.publicUrlHint", { uri: redirectUri })}
                        >
                            <input {...text("public_url", true)} placeholder="https://lancy.corp.example" />
                        </Field>
                        <Field label={t("directory.scopes")} error={errors.oidc_scopes}>
                            <input {...text("oidc_scopes")} />
                        </Field>
                        <div className="grid grid-cols-3 gap-4">
                            <Field label={t("directory.usernameClaim")} error={errors.oidc_username_claim}>
                                <input {...text("oidc_username_claim")} />
                            </Field>
                            <Field label={t("directory.displayNameClaim")} error={errors.oidc_display_name_claim}>
                                <input {...text("oidc_display_name_claim")} />
                            </Field>
                            <Field
                                label={t("directory.groupsClaim")}
                                error={errors.oidc_groups_claim}
                                hint={t("directory.groupsClaimHint")}
                            >
                                <input {...text("oidc_groups_claim")} />
                            </Field>
                        </div>
                        <Field label={t("directory.adminGroup")} optional hint={t("directory.adminGroupOidcHint")}>
                            <input {...text("oidc_admin_group", true)} placeholder="/lancy-admins" />
                        </Field>
                        <Field label={t("setup.caPem")} optional error={errors.oidc_ca_pem} hint={t("setup.caPemHint")}>
                            <textarea
                                {...text("oidc_ca_pem", true)}
                                rows={3}
                                className={cn(input, "font-mono text-[12px]", errors.oidc_ca_pem && "border-destructive")}
                            />
                        </Field>
                    </>
                )}
            </Stage>

            <Stage
                n={3}
                title={t("directory.check")}
                hint={t(form.method === "ldap" ? "directory.checkLdapHint" : "directory.checkOidcHint")}
            >
                <Button
                    className="w-fit"
                    variant="secondary"
                    onClick={() => run(async () => setChecked(await api.checkDirectory(form)))}
                    disabled={busy || !valid}
                >
                    {t("directory.checkButton")}
                </Button>
                {!valid && <p className="text-[12px] text-destructive">{t("directory.fixFirst")}</p>}
                {checked && <StepList steps={checked} />}
            </Stage>

            <Stage
                n={4}
                title={t("directory.tryLogin")}
                hint={t(form.method === "ldap" ? "directory.tryLdapHint" : "directory.tryOidcHint")}
            >
                {form.method === "ldap" && (
                    <div className="grid grid-cols-2 gap-4">
                        <Field label={t("setup.testUser")}>
                            <input className={input} value={testUser} onChange={(e) => setTestUser(e.target.value)} autoComplete="off" />
                        </Field>
                        <Field label={t("setup.testPassword")}>
                            <input
                                className={input}
                                type="password"
                                value={testPassword}
                                onChange={(e) => setTestPassword(e.target.value)}
                                autoComplete="off"
                            />
                        </Field>
                    </div>
                )}
                <Button
                    className="flex w-fit items-center gap-2"
                    variant="secondary"
                    onClick={tryLogin}
                    disabled={busy || !valid || (form.method === "ldap" && (!testUser || !testPassword))}
                >
                    {form.method === "oidc" && <ExternalLink className="h-4 w-4" />}
                    {t(form.method === "ldap" ? "directory.tryLdapButton" : "directory.tryOidcButton")}
                </Button>
                {tried && <StepList steps={tried} />}
            </Stage>

            <div className="flex items-center gap-3">
                <SaveButton
                    dirty={dirty}
                    valid={valid}
                    busy={busy}
                    onSave={() =>
                        run(async () => {
                            const next = await api.saveDirectory(form);
                            setSaved(next);
                            setForm(settingsOf(next));
                            setNotice({ ok: true, text: t("setup.saved") });
                        })
                    }
                />
                <Notice notice={notice} />
            </div>
        </>
    );
}

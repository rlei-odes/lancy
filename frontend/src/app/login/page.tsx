"use client";

import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { Logo } from "@/components/app-frame";

export default function LoginPage() {
    const { t, lang, setLang } = useI18n();
    const router = useRouter();
    const [username, setUsername] = useState("");
    const [password, setPassword] = useState("");
    const [error, setError] = useState<string | null>(null);
    const [busy, setBusy] = useState(false);
    const [methods, setMethods] = useState<{ method: "ldap" | "oidc"; local_login: boolean } | null>(null);

    useEffect(() => {
        // Sent here by an ended session, or back from the OIDC provider without one: say why.
        const back = new URLSearchParams(window.location.search).get("error");
        if (back) setError(t(back === "session" ? "error.session" : back === "disabled" ? "login.disabled" : "login.providerFailed"));
        api.loginMethods()
            .then(setMethods)
            .catch(() => setMethods({ method: "ldap", local_login: false }));
    }, [t]);

    // With an OIDC provider the password form is for local accounts only
    // (development, LOCAL_LOGIN).
    const sso = methods?.method === "oidc";
    const passwordForm = !sso || methods?.local_login;

    const submit = async (e: FormEvent) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try {
            await api.login(username, password);
            router.replace("/");
        } catch (err) {
            if (err instanceof ApiError && err.status === 429)
                setError(t("login.tooMany", { minutes: Math.max(1, Math.ceil((err.retryAfter ?? 60) / 60)) }));
            else setError(err instanceof ApiError && err.status === 503 ? t("login.unreachable") : t("login.wrong"));
            setBusy(false);
        }
    };

    return (
        <main className="flex min-h-dvh items-center justify-center px-4">
            <form onSubmit={submit} className="flex w-full max-w-sm flex-col gap-4 rounded-xl border border-border bg-card p-8 shadow-sm">
                <div className="flex items-center gap-2.5">
                    <Logo className="h-10 w-10" />
                    <h1 className="flex-1 text-lg font-semibold">{t("login.title")}</h1>
                    <button
                        type="button"
                        onClick={() => setLang(lang === "en" ? "de" : "en")}
                        className="text-sm text-muted-foreground hover:text-foreground"
                    >
                        {t("menu.language")}
                    </button>
                </div>
                {sso && (
                    <a
                        href="/api/v1/auth/oidc/login"
                        className="rounded-lg bg-primary px-4 py-2 text-center font-medium text-primary-foreground"
                    >
                        {t("login.sso")}
                    </a>
                )}
                {sso && passwordForm && <p className="pt-2 text-center text-[13px] text-muted-foreground">{t("login.localOnly")}</p>}
                {passwordForm && (
                    <>
                        <label className="flex flex-col gap-1 text-sm">
                            {t("login.username")}
                            <input
                                autoFocus={!sso}
                                autoComplete="username"
                                value={username}
                                onChange={(e) => setUsername(e.target.value)}
                                className="rounded-lg border border-border bg-background px-3 py-2 outline-none focus:border-primary"
                            />
                        </label>
                        <label className="flex flex-col gap-1 text-sm">
                            {t("login.password")}
                            <input
                                type="password"
                                autoComplete="current-password"
                                value={password}
                                onChange={(e) => setPassword(e.target.value)}
                                className="rounded-lg border border-border bg-background px-3 py-2 outline-none focus:border-primary"
                            />
                        </label>
                    </>
                )}
                {error && <p className="text-sm text-destructive">{error}</p>}
                {passwordForm && (
                    <button
                        type="submit"
                        disabled={busy || !username || !password}
                        className={
                            sso
                                ? "rounded-lg border border-border px-4 py-2 font-medium disabled:opacity-50"
                                : "rounded-lg bg-primary px-4 py-2 font-medium text-primary-foreground disabled:opacity-50"
                        }
                    >
                        {t("login.submit")}
                    </button>
                )}
            </form>
        </main>
    );
}

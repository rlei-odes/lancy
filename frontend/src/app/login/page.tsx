"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

export default function LoginPage() {
    const { t, lang, setLang } = useI18n();
    const router = useRouter();
    const [username, setUsername] = useState("");
    const [password, setPassword] = useState("");
    const [error, setError] = useState<string | null>(null);
    const [busy, setBusy] = useState(false);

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
                <div className="flex items-center gap-2">
                    <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-primary font-semibold text-primary-foreground">L</span>
                    <h1 className="flex-1 text-lg font-semibold">{t("login.title")}</h1>
                    <button type="button" onClick={() => setLang(lang === "en" ? "de" : "en")} className="text-sm text-muted-foreground hover:text-foreground">
                        {t("menu.language")}
                    </button>
                </div>
                <label className="flex flex-col gap-1 text-sm">
                    {t("login.username")}
                    <input
                        autoFocus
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
                {error && <p className="text-sm text-destructive">{error}</p>}
                <button
                    type="submit"
                    disabled={busy || !username || !password}
                    className="rounded-lg bg-primary px-4 py-2 font-medium text-primary-foreground disabled:opacity-50"
                >
                    {t("login.submit")}
                </button>
            </form>
        </main>
    );
}

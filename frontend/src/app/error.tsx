"use client";

import { useEffect } from "react";
import { useI18n } from "@/lib/i18n";
import { Button, errorText } from "@/components/admin-ui";

/** Any page that fails to render (the session not loaded, a bug): what went
 *  wrong and a way to try again, instead of a blank page. */
export default function PageError({ error, reset }: { error: Error; reset: () => void }) {
    const { t } = useI18n();
    useEffect(() => console.error(error), [error]);
    return (
        <main className="flex h-dvh items-center justify-center p-6">
            <div className="flex max-w-md flex-col items-start gap-3">
                <h1 className="text-lg font-semibold">{t("error.title")}</h1>
                <p className="break-words text-sm text-muted-foreground">{t("error.hint", { detail: errorText(error) })}</p>
                <Button onClick={reset}>{t("error.retry")}</Button>
            </div>
        </main>
    );
}

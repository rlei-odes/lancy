"use client";

import { useEffect, useState } from "react";
import { api, TestStep } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { Button, errorText, PageTitle, StepList } from "@/components/admin-ui";

/** Where a test login at the OIDC provider ends (the callback sends the
 *  window here): shows the result and hands it to the settings page that
 *  opened this window. */
export default function OidcTestPage() {
    const { t } = useI18n();
    const [steps, setSteps] = useState<TestStep[] | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [opened, setOpened] = useState(false);

    useEffect(() => {
        const state = new URLSearchParams(window.location.search).get("state") ?? "";
        setOpened(!!window.opener);
        api.oidcTestResult(state)
            .then((r) => {
                setSteps(r.steps);
                window.opener?.postMessage({ oidcTest: state }, window.location.origin);
            })
            .catch((e) => setError(errorText(e)));
    }, []);

    return (
        <>
            <PageTitle title={t("directory.tryLogin")} hint={t("directory.testWindowHint")} />
            {error && <p className="text-sm text-destructive">{error}</p>}
            {steps && <StepList steps={steps} />}
            {opened && (
                <Button variant="secondary" className="w-fit" onClick={() => window.close()}>
                    {t("directory.closeWindow")}
                </Button>
            )}
        </>
    );
}

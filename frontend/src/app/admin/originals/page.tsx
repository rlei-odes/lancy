"use client";

import { useCallback, useEffect, useState } from "react";
import { api, DocumentSource, OriginalsCache } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { Button, Card, errorText, Notice, PageTitle } from "@/components/admin-ui";

const size = (bytes: number) =>
    bytes < 1024 * 1024
        ? `${Math.round(bytes / 1024)} KB`
        : bytes < 1024 ** 3
          ? `${(bytes / 1024 / 1024).toFixed(1)} MB`
          : `${(bytes / 1024 ** 3).toFixed(1)} GB`;

/** The document sources a KB's originals can come from, and the originals cache with its limits; empty it. */
export default function OriginalsPage() {
    const { t, locale } = useI18n();
    const [data, setData] = useState<{ sources: DocumentSource[]; cache: OriginalsCache } | null>(null);
    const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
    const [busy, setBusy] = useState(false);

    const load = useCallback(
        () =>
            api
                .originals()
                .then(setData)
                .catch((e) => setNotice({ ok: false, text: errorText(e) })),
        [],
    );
    useEffect(() => {
        load();
    }, [load]);

    const clear = async () => {
        if (!window.confirm(t("originals.clearConfirm"))) return;
        setBusy(true);
        try {
            const r = await api.clearOriginals();
            setNotice({ ok: true, text: t("originals.cleared", { files: r.files }) });
            await load();
        } catch (e) {
            setNotice({ ok: false, text: errorText(e) });
        }
        setBusy(false);
    };

    const when = (seconds: number | null) => (seconds === null ? "—" : new Date(seconds * 1000).toLocaleString(locale));

    if (!data) return <Notice notice={notice} />;
    const { sources, cache } = data;
    const kbs = Object.entries(cache.kbs).filter(([, c]) => c.files > 0);

    return (
        <>
            <PageTitle title={t("originals.title")} hint={t("originals.hint")} />
            <Card>
                <div>
                    <h2 className="font-semibold">{t("originals.sources")}</h2>
                    <p className="mt-1 text-[13px] text-muted-foreground">{t("originals.sourcesHint")}</p>
                </div>
                {sources.length === 0 ? (
                    <p className="text-sm text-muted-foreground">{t("originals.noSources")}</p>
                ) : (
                    <table className="w-full text-sm">
                        <thead className="text-left text-[12px] text-muted-foreground">
                            <tr>
                                <th className="py-1 font-medium">{t("originals.source")}</th>
                                <th className="py-1 font-medium">{t("originals.host")}</th>
                                <th className="py-1 font-medium">{t("originals.auth")}</th>
                                <th className="py-1 font-medium">{t("originals.usedBy")}</th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-border">
                            {sources.map((s) => (
                                <tr key={s.name}>
                                    <td className="py-1.5">
                                        {s.title} <span className="font-mono text-[11px] text-muted-foreground">{s.name}</span>
                                    </td>
                                    <td className="py-1.5 font-mono text-[12px]">{s.host}</td>
                                    <td className="py-1.5">{s.auth ?? t("originals.authNone")}</td>
                                    <td className="py-1.5">{s.kbs.length ? s.kbs.join(", ") : t("originals.unused")}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                )}
            </Card>
            <Card>
                <div>
                    <h2 className="font-semibold">{t("originals.cache")}</h2>
                    <p className="mt-1 text-[13px] text-muted-foreground">
                        {t("originals.cacheHint", { days: cache.max_days, size: size(cache.max_bytes) })}
                    </p>
                </div>
                {cache.files === 0 ? (
                    <p className="text-sm text-muted-foreground">{t("originals.empty")}</p>
                ) : (
                    <>
                        <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-4">
                            <dt className="text-muted-foreground">{t("originals.files")}</dt>
                            <dd className="tabular-nums">{cache.files}</dd>
                            <dt className="text-muted-foreground">{t("originals.size")}</dt>
                            <dd className="tabular-nums">
                                {size(cache.bytes)} / {size(cache.max_bytes)}
                            </dd>
                            <dt className="text-muted-foreground">{t("originals.oldestUse")}</dt>
                            <dd>{when(cache.oldest_use)}</dd>
                            <dt className="text-muted-foreground">{t("originals.newestUse")}</dt>
                            <dd>{when(cache.newest_use)}</dd>
                        </dl>
                        {kbs.length > 0 && (
                            <table className="w-full text-sm">
                                <thead className="text-left text-[12px] text-muted-foreground">
                                    <tr>
                                        <th className="py-1 font-medium">{t("originals.perKb")}</th>
                                        <th className="py-1 text-right font-medium">{t("originals.files")}</th>
                                        <th className="py-1 text-right font-medium">{t("originals.size")}</th>
                                    </tr>
                                </thead>
                                <tbody className="divide-y divide-border">
                                    {kbs.map(([kb, c]) => (
                                        <tr key={kb}>
                                            <td className="py-1.5 font-mono text-[13px]">{kb}</td>
                                            <td className="py-1.5 text-right tabular-nums">{c.files}</td>
                                            <td className="py-1.5 text-right tabular-nums">{size(c.bytes)}</td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        )}
                    </>
                )}
                <div className="flex flex-wrap items-center gap-3">
                    <Button variant="danger" busy={busy} disabled={cache.files === 0} onClick={clear}>
                        {t("originals.clear")}
                    </Button>
                    <Notice notice={notice} />
                </div>
            </Card>
        </>
    );
}

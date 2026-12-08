"use client";

/** UI text in English (the default, en.ts) and German (de.ts). A dictionary,
 *  not a library: the provider below picks the language and fills in the
 *  variables. */

import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from "react";
import { de } from "./de";
import { en, type Key } from "./en";

export type { Key };

export type Lang = "en" | "de";
const dictionaries: Record<Lang, Record<Key, string>> = { en, de };
const STORAGE_KEY = "lancy.lang";

// Dates and times: Swiss format in German (31.12.2026), day first in English.
const locales: Record<Lang, string> = { en: "en-GB", de: "de-CH" };

type I18n = {
    lang: Lang;
    locale: string;
    setLang: (lang: Lang) => void;
    t: (key: Key, vars?: Record<string, string | number>) => string;
};

const Context = createContext<I18n | null>(null);

export function I18nProvider({ children }: { children: ReactNode }) {
    const [lang, setLangState] = useState<Lang>("en");

    // A per-browser convenience; the UI works the same without storage.
    useEffect(() => {
        try {
            const saved = window.localStorage.getItem(STORAGE_KEY);
            if (saved === "en" || saved === "de") setLangState(saved);
        } catch {
            // Storage blocked: English stays.
        }
    }, []);

    const setLang = useCallback((next: Lang) => {
        setLangState(next);
        try {
            window.localStorage.setItem(STORAGE_KEY, next);
        } catch {
            // Storage blocked: the choice lasts for this page.
        }
    }, []);

    const t = useCallback(
        (key: Key, vars?: Record<string, string | number>) =>
            Object.entries(vars ?? {}).reduce((text, [k, v]) => text.replaceAll(`{${k}}`, String(v)), dictionaries[lang][key]),
        [lang],
    );

    return <Context.Provider value={{ lang, locale: locales[lang], setLang, t }}>{children}</Context.Provider>;
}

export function useI18n(): I18n {
    const value = useContext(Context);
    if (!value) throw new Error("useI18n outside I18nProvider");
    return value;
}

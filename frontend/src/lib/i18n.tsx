"use client";

/** UI text in English (the default) and German (Swiss spelling: ss, never ß;
 *  formal "Sie"; dates as 31.12.2026). A dictionary, not a library: the UI
 *  has a few dozen strings. */

import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from "react";

const en = {
    appName: "Lancy",
    "login.title": "Log in",
    "login.username": "User name",
    "login.password": "Password",
    "login.submit": "Log in",
    "login.wrong": "Wrong user name or password.",
    "login.unreachable": "The directory cannot be reached. Please try again later.",
    "chat.new": "New chat",
    "chat.searchChats": "Search chats",
    "chat.conversationMenu": "Chat options",
    "chat.rename": "Rename",
    "chat.delete": "Delete",
    "chat.deleteConfirm": "Delete this chat? It is removed from your list.",
    "chat.cancel": "Cancel",
    "chat.listError": "Chats could not be loaded: {detail}",
    "chat.loading": "Loading the chat…",
    "chat.notFound": "This chat does not exist, or you have no access to it.",
    "chat.loadError": "The chat could not be loaded: {detail}",
    "period.today": "Today",
    "period.yesterday": "Yesterday",
    "period.previous7Days": "Previous 7 days",
    "period.previous30Days": "Previous 30 days",
    "chat.welcome": "Ask a question about your documents.",
    "chat.placeholder": "Ask a question…",
    "chat.send": "Send",
    "chat.kb": "Knowledge base",
    "chat.noKb": "You have no access to a knowledge base. Please ask your administrator.",
    "chat.agent": "Search further",
    "chat.agentHint": "The model may search again for parts of the question the first passages do not cover.",
    "chat.superseded": "Include superseded",
    "chat.supersededHint": "Also search superseded and invalid versions of documents; they are marked.",
    "chat.thinking": "Searching and writing…",
    "error.session": "Your session has ended. Please log in again.",
    "error.gone": "This chat no longer exists, or you no longer have access to its knowledge base. ({detail})",
    "error.server": "The server could not finish the answer. Please try again; if it keeps failing, tell your administrator. ({detail})",
    "error.refused": "The server refused the question. ({detail})",
    "error.unreachable": "The server cannot be reached. Please check your connection and try again.",
    "error.failed": "The answer could not be completed. Please try again. ({detail})",
    "live.searching": "Searching the documents…",
    "live.searchingFor": "Searching for {query}…",
    "live.checking": "Checking the passages…",
    "live.writing": "Writing the answer…",
    "answer.partial": "Partly answered. Missing: {missing}",
    "answer.insufficient": "The documents do not answer this question.",
    "answer.documents": "{count} documents · {cited} cited",
    "answer.copy": "Copy",
    "answer.copied": "Copied",
    "answer.searches": "{count} searches",
    "answer.search": "1 search",
    "answer.noSearch": "No new search",
    "answer.stepConversation": "From the chat",
    "answer.stepCarried": "{count} passages of the previous answer",
    "answer.stepQuestion": "Question",
    "answer.stepAgent": "Searched for",
    "answer.stepNew": "{count} new",
    "answer.stepRepeat": "repeated, refused",
    "answer.parts": "Parts of the question",
    "answer.partMissing": "not found",
    "answer.stoppedAtLimit": "Stopped at the search limit.",
    "docs.title": "Documents",
    "docs.all": "All",
    "docs.cited": "Cited",
    "docs.none": "Ask a question to see the documents behind the answer.",
    "docs.passages": "{count} passages",
    "docs.passage": "1 passage",
    "docs.pages": "p. {pages}",
    "docs.superseded": "superseded",
    "docs.invalid": "invalid",
    "docs.revision": "Rev. {revision}",
    "docs.showMore": "Show more",
    "docs.showLess": "Show less",
    "menu.setup": "Setup",
    "menu.chat": "Chat",
    "menu.language": "Deutsch",
    "menu.logout": "Log out",
    "setup.title": "Setup",
    "setup.directory": "Directory (LDAPS)",
    "setup.directoryHint": "Users log in with their directory account. Test the settings with a test user before saving.",
    "setup.url": "URL",
    "setup.bindTemplate": "Bind name",
    "setup.bindTemplateHint": "{username} is replaced, e.g. {username}@corp.example (AD) or uid={username},ou=people,dc=corp,dc=example",
    "setup.baseDn": "Base DN",
    "setup.userAttribute": "User name attribute",
    "setup.displayNameAttribute": "Display name attribute",
    "setup.searchBindDn": "Lookup account (optional)",
    "setup.searchBindPassword": "Its password comes from LDAP_SEARCH_BIND_PASSWORD: {state}.",
    "setup.set": "set",
    "setup.notSet": "not set",
    "setup.caPem": "CA certificate (PEM, optional)",
    "setup.caPemHint": "Without it, the system's CAs verify the directory's certificate.",
    "setup.adminGroup": "Admin group (DN)",
    "setup.timeout": "Timeout (seconds)",
    "setup.testUser": "Test user",
    "setup.testPassword": "Test password",
    "setup.test": "Test",
    "setup.save": "Save",
    "setup.saved": "Saved. The settings apply from the next login.",
    "setup.adminsOnly": "Only administrators can change the setup.",
    "setup.localLogin": "Local accounts are {state} (LOCAL_LOGIN).",
    "setup.on": "on",
    "setup.off": "off",
    "step.settings": "Settings",
    "step.connection": "Connection",
    "step.bind": "Bind",
    "step.entry": "User entry",
    "step.groups": "Groups",
    "step.admin group": "Admin group",
};

export type Key = keyof typeof en;

const de: Record<Key, string> = {
    appName: "Lancy",
    "login.title": "Anmelden",
    "login.username": "Benutzername",
    "login.password": "Passwort",
    "login.submit": "Anmelden",
    "login.wrong": "Benutzername oder Passwort ist falsch.",
    "login.unreachable": "Das Verzeichnis ist nicht erreichbar. Bitte versuchen Sie es später erneut.",
    "chat.new": "Neuer Chat",
    "chat.searchChats": "Chats durchsuchen",
    "chat.conversationMenu": "Chat-Optionen",
    "chat.rename": "Umbenennen",
    "chat.delete": "Löschen",
    "chat.deleteConfirm": "Diesen Chat löschen? Er wird aus Ihrer Liste entfernt.",
    "chat.cancel": "Abbrechen",
    "chat.listError": "Die Chats konnten nicht geladen werden: {detail}",
    "chat.loading": "Chat wird geladen…",
    "chat.notFound": "Diesen Chat gibt es nicht, oder Sie haben keinen Zugriff darauf.",
    "chat.loadError": "Der Chat konnte nicht geladen werden: {detail}",
    "period.today": "Heute",
    "period.yesterday": "Gestern",
    "period.previous7Days": "Letzte 7 Tage",
    "period.previous30Days": "Letzte 30 Tage",
    "chat.welcome": "Stellen Sie eine Frage zu Ihren Dokumenten.",
    "chat.placeholder": "Frage stellen…",
    "chat.send": "Senden",
    "chat.kb": "Wissensbasis",
    "chat.noKb": "Sie haben keinen Zugriff auf eine Wissensbasis. Bitte wenden Sie sich an Ihre Administration.",
    "chat.agent": "Weiter suchen",
    "chat.agentHint": "Das Modell darf erneut suchen, wenn die ersten Passagen Teile der Frage nicht abdecken.",
    "chat.superseded": "Ersetzte einbeziehen",
    "chat.supersededHint": "Auch ersetzte und ungültige Versionen von Dokumenten durchsuchen; sie werden markiert.",
    "chat.thinking": "Suche und schreibe…",
    "error.session": "Ihre Sitzung ist abgelaufen. Bitte melden Sie sich erneut an.",
    "error.gone": "Diesen Chat gibt es nicht mehr, oder Sie haben keinen Zugriff mehr auf seine Wissensbasis. ({detail})",
    "error.server": "Der Server konnte die Antwort nicht fertigstellen. Bitte versuchen Sie es erneut; wenn es weiterhin fehlschlägt, wenden Sie sich an Ihre Administration. ({detail})",
    "error.refused": "Der Server hat die Frage abgelehnt. ({detail})",
    "error.unreachable": "Der Server ist nicht erreichbar. Bitte prüfen Sie Ihre Verbindung und versuchen Sie es erneut.",
    "error.failed": "Die Antwort konnte nicht fertiggestellt werden. Bitte versuchen Sie es erneut. ({detail})",
    "live.searching": "Durchsuche die Dokumente…",
    "live.searchingFor": "Suche nach {query}…",
    "live.checking": "Prüfe die Passagen…",
    "live.writing": "Schreibe die Antwort…",
    "answer.partial": "Teilweise beantwortet. Es fehlt: {missing}",
    "answer.insufficient": "Die Dokumente beantworten diese Frage nicht.",
    "answer.documents": "{count} Dokumente · {cited} zitiert",
    "answer.copy": "Kopieren",
    "answer.copied": "Kopiert",
    "answer.searches": "{count} Suchen",
    "answer.search": "1 Suche",
    "answer.noSearch": "Keine neue Suche",
    "answer.stepConversation": "Aus dem Chat",
    "answer.stepCarried": "{count} Passagen der vorherigen Antwort",
    "answer.stepQuestion": "Frage",
    "answer.stepAgent": "Gesucht nach",
    "answer.stepNew": "{count} neu",
    "answer.stepRepeat": "wiederholt, abgelehnt",
    "answer.parts": "Teile der Frage",
    "answer.partMissing": "nicht gefunden",
    "answer.stoppedAtLimit": "Beim Suchlimit beendet.",
    "docs.title": "Dokumente",
    "docs.all": "Alle",
    "docs.cited": "Zitiert",
    "docs.none": "Stellen Sie eine Frage, um die Dokumente hinter der Antwort zu sehen.",
    "docs.passages": "{count} Passagen",
    "docs.passage": "1 Passage",
    "docs.pages": "S. {pages}",
    "docs.superseded": "ersetzt",
    "docs.invalid": "ungültig",
    "docs.revision": "Rev. {revision}",
    "docs.showMore": "Mehr anzeigen",
    "docs.showLess": "Weniger anzeigen",
    "menu.setup": "Einrichtung",
    "menu.chat": "Chat",
    "menu.language": "English",
    "menu.logout": "Abmelden",
    "setup.title": "Einrichtung",
    "setup.directory": "Verzeichnis (LDAPS)",
    "setup.directoryHint":
        "Benutzer melden sich mit ihrem Verzeichniskonto an. Testen Sie die Einstellungen mit einem Testbenutzer, bevor Sie sie speichern.",
    "setup.url": "URL",
    "setup.bindTemplate": "Bind-Name",
    "setup.bindTemplateHint":
        "{username} wird ersetzt, z. B. {username}@corp.example (AD) oder uid={username},ou=people,dc=corp,dc=example",
    "setup.baseDn": "Basis-DN",
    "setup.userAttribute": "Attribut des Benutzernamens",
    "setup.displayNameAttribute": "Attribut des Anzeigenamens",
    "setup.searchBindDn": "Suchkonto (optional)",
    "setup.searchBindPassword": "Sein Passwort kommt aus LDAP_SEARCH_BIND_PASSWORD: {state}.",
    "setup.set": "gesetzt",
    "setup.notSet": "nicht gesetzt",
    "setup.caPem": "CA-Zertifikat (PEM, optional)",
    "setup.caPemHint": "Ohne es prüfen die CAs des Systems das Zertifikat des Verzeichnisses.",
    "setup.adminGroup": "Admin-Gruppe (DN)",
    "setup.timeout": "Zeitlimit (Sekunden)",
    "setup.testUser": "Testbenutzer",
    "setup.testPassword": "Testpasswort",
    "setup.test": "Testen",
    "setup.save": "Speichern",
    "setup.saved": "Gespeichert. Die Einstellungen gelten ab der nächsten Anmeldung.",
    "setup.adminsOnly": "Nur Administratoren können die Einrichtung ändern.",
    "setup.localLogin": "Lokale Konten sind {state} (LOCAL_LOGIN).",
    "setup.on": "eingeschaltet",
    "setup.off": "ausgeschaltet",
    "step.settings": "Einstellungen",
    "step.connection": "Verbindung",
    "step.bind": "Bind",
    "step.entry": "Benutzereintrag",
    "step.groups": "Gruppen",
    "step.admin group": "Admin-Gruppe",
};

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

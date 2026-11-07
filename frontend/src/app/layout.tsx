import type { Metadata } from "next";
import { ReactNode } from "react";
import { I18nProvider } from "@/lib/i18n";
import { THEME_SCRIPT } from "@/lib/theme";
import "./globals.css";

export const metadata: Metadata = { title: "Lancy" };

export default function RootLayout({ children }: { children: ReactNode }) {
    return (
        // The theme script sets data-theme before React runs, so the attribute differs from the server's HTML on purpose.
        <html lang="en" suppressHydrationWarning>
            <head>
                <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
            </head>
            <body className="font-sans antialiased">
                <I18nProvider>{children}</I18nProvider>
            </body>
        </html>
    );
}

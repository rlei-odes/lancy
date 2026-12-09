import type { Metadata } from "next";
import { JetBrains_Mono, Orbitron } from "next/font/google";
import { ReactNode } from "react";
import { I18nProvider } from "@/lib/i18n";
import { THEME_SCRIPT } from "@/lib/theme";
import "./globals.css";

export const metadata: Metadata = { title: "Lancy" };

// The cyber theme's fonts (lancy.tech's), bundled at build time and served by
// the app; not preloaded, so only the cyber theme downloads them.
const orbitron = Orbitron({ subsets: ["latin"], variable: "--font-orbitron", display: "swap", preload: false });
const jetbrainsMono = JetBrains_Mono({ subsets: ["latin", "latin-ext"], variable: "--font-jetbrains", display: "swap", preload: false });

export default function RootLayout({ children }: { children: ReactNode }) {
    return (
        // The theme script sets data-theme before React runs, so the attribute differs from the server's HTML on purpose.
        <html lang="en" className={`${orbitron.variable} ${jetbrainsMono.variable}`} suppressHydrationWarning>
            <head>
                <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
            </head>
            <body className="font-sans antialiased">
                <I18nProvider>{children}</I18nProvider>
            </body>
        </html>
    );
}

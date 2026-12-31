import type { Metadata } from "next";
import { IBM_Plex_Mono, IBM_Plex_Sans, JetBrains_Mono, Orbitron } from "next/font/google";
import { ReactNode } from "react";
import { I18nProvider } from "@/lib/i18n";
import { THEME_SCRIPT } from "@/lib/theme";
import "./globals.css";

export const metadata: Metadata = { title: "Lancy" };

// The cyber theme's fonts (lancy.tech's) and the paper theme's (IBM Plex),
// bundled at build time and served by the app; not preloaded, so only the
// theme that uses them downloads them.
const orbitron = Orbitron({ subsets: ["latin"], variable: "--font-orbitron", display: "swap", preload: false });
const jetbrainsMono = JetBrains_Mono({ subsets: ["latin", "latin-ext"], variable: "--font-jetbrains", display: "swap", preload: false });
const plexSans = IBM_Plex_Sans({ subsets: ["latin", "latin-ext"], variable: "--font-plex-sans", display: "swap", preload: false });
const plexMono = IBM_Plex_Mono({
    subsets: ["latin", "latin-ext"],
    weight: ["400", "500", "600"],
    variable: "--font-plex-mono",
    display: "swap",
    preload: false,
});
const fonts = [orbitron, jetbrainsMono, plexSans, plexMono].map((font) => font.variable).join(" ");

export default function RootLayout({ children }: { children: ReactNode }) {
    return (
        // The theme script sets data-theme before React runs, so the attribute differs from the server's HTML on purpose.
        <html lang="en" className={fonts} suppressHydrationWarning>
            <head>
                <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
            </head>
            <body className="font-sans antialiased">
                <I18nProvider>{children}</I18nProvider>
            </body>
        </html>
    );
}

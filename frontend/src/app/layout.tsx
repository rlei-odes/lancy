import type { Metadata } from "next";
import { ReactNode } from "react";
import { I18nProvider } from "@/lib/i18n";
import "./globals.css";

export const metadata: Metadata = { title: "Lancy" };

export default function RootLayout({ children }: { children: ReactNode }) {
    return (
        <html lang="en">
            <body className="font-sans antialiased">
                <I18nProvider>{children}</I18nProvider>
            </body>
        </html>
    );
}

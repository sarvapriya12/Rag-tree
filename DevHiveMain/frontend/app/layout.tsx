import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";
import { THEME_BOOT } from "@/lib/theme-boot";
import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/components.css";
import "./styles/shell.css";
import "./styles/code.css";
import "./styles/pages/overview.css";
import "./styles/pages/ask.css";
import "./styles/pages/guide.css";
import "./styles/pages/history.css";
import "./styles/pages/people.css";
import "./styles/pages/account.css";
import "./styles/pages/auth.css";
import "./styles/pages/how.css";

// IBM Plex, self-hosted (SIL Open Font License, see app/fonts/OFL.txt): Sans for the interface and answers,
// Mono for paths, symbols, commit ids and line numbers, which is what this product is about.
const plexSans = localFont({ src: "./fonts/IBMPlexSans-var.woff2", variable: "--font-sans", weight: "100 700", display: "swap" });
const plexMono = localFont({
  src: [{ path: "./fonts/IBMPlexMono-400.woff2", weight: "400" }, { path: "./fonts/IBMPlexMono-500.woff2", weight: "500" }],
  variable: "--font-mono", display: "swap",
});

export const metadata: Metadata = {
  title: { default: "DevHive", template: "%s · DevHive" },
  description: "A workspace that remembers why code changed",
};

export const viewport: Viewport = {
  themeColor: [{ media: "(prefers-color-scheme: light)", color: "#fafafa" },
               { media: "(prefers-color-scheme: dark)", color: "#07080a" }],
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  // The boot script sets data-theme on <html> before first paint, so the server markup and the client differ on purpose.
  return <html lang="en" className={`${plexSans.variable} ${plexMono.variable}`} suppressHydrationWarning>
    <head><script dangerouslySetInnerHTML={{ __html: THEME_BOOT }} /></head>
    <body>{children}</body></html>;
}

import type { Metadata, Viewport } from "next";
import { headers } from "next/headers";

import { AppShell } from "@/components/app-shell";
import { Providers } from "@/components/providers";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "RAGZentro AI", template: "%s · RAGZentro AI" },
  description: "One Platform. Unlimited AI Intelligence. Open-source RAG and agentic AI platform.",
  applicationName: "RAGZentro AI",
  icons: { icon: [{ url: "/icon.svg", type: "image/svg+xml" }, { url: "/favicon.ico" }] },
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: dark)", color: "#070a14" },
    { media: "(prefers-color-scheme: light)", color: "#f6f7fb" },
  ],
};

export default async function RootLayout({ children }: LayoutProps<"/">) {
  // Reading the request makes every page render per request, so Next.js can put the proxy's CSP nonce on
  // each of its scripts (see src/proxy.ts).
  await headers();
  // Dark ("Midnight") is the default theme; the toggle switches the class on <html>.
  return (
    <html lang="en" className="dark h-full antialiased" suppressHydrationWarning>
      <body className="min-h-full font-sans">
        <Providers>
          <AppShell>{children}</AppShell>
        </Providers>
      </body>
    </html>
  );
}

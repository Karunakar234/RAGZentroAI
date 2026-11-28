"use client";

import { PanelLeftClose, PanelLeftOpen, Search } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { type ReactNode, Suspense, useState } from "react";

import { ThemeToggle } from "@/components/theme-toggle";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { CURRENT_RELEASE, NAVIGATION } from "@/lib/navigation";
import { cn } from "@/lib/utils";

export function AppShell({ children }: { children: ReactNode }) {
  const [collapsed, setCollapsed] = useState(false);

  return (
    <div className="flex min-h-screen">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 glass rounded-lg px-3 py-2">
        Skip to content
      </a>

      <aside
        aria-label="Primary"
        className={cn(
          "glass sticky top-0 hidden h-screen shrink-0 flex-col border-y-0 border-l-0 transition-[width] duration-200 md:flex",
          collapsed ? "w-16" : "w-64",
        )}
      >
        <div className="flex h-14 items-center gap-2 px-4">
          <span aria-hidden="true" className="grid h-7 w-7 place-items-center rounded-lg bg-gradient-to-br from-accent to-accent-2 text-xs font-bold text-white">
            RZ
          </span>
          {!collapsed && <span className="font-semibold tracking-tight">RAGZentro AI</span>}
        </div>

        <nav className="flex-1 overflow-y-auto px-2 pb-4">
          {/* The pathname is runtime data on dynamic routes (Cache Components), so the active-link
              highlight streams in; the fallback renders the same links without it. */}
          <Suspense fallback={<NavLinks collapsed={collapsed} pathname={null} />}>
            <ActiveNavLinks collapsed={collapsed} />
          </Suspense>
        </nav>

        <div className="p-2">
          <Button variant="ghost" size="sm" className="w-full justify-start" onClick={() => setCollapsed((c) => !c)}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}>
            {collapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
            {!collapsed && "Collapse"}
          </Button>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="glass sticky top-0 z-10 flex h-14 items-center gap-3 border-x-0 border-t-0 px-4 md:px-6">
          <span className="font-semibold md:hidden">RAGZentro AI</span>
          <div className="glass hidden h-9 max-w-md flex-1 items-center gap-2 rounded-xl px-3 text-sm text-muted sm:flex"
            aria-label="Global search (available in a later release)">
            <Search aria-hidden="true" className="h-4 w-4" />
            <span>Search & commands</span>
            <kbd className="ml-auto rounded border border-glass-border px-1.5 text-[10px]">Ctrl K</kbd>
          </div>
          <div className="ml-auto flex items-center gap-2">
            <Badge tone="accent">{CURRENT_RELEASE}</Badge>
            <ThemeToggle />
          </div>
        </header>
        <main id="main" className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 md:px-6 md:py-8">{children}</main>
      </div>
    </div>
  );
}

function ActiveNavLinks({ collapsed }: { collapsed: boolean }) {
  return <NavLinks collapsed={collapsed} pathname={usePathname()} />;
}

function NavLinks({ collapsed, pathname }: { collapsed: boolean; pathname: string | null }) {
  return (
    <>
    {NAVIGATION.map((group) => (
      <div key={group.title} className="mt-4">
        {!collapsed && <p className="px-2 pb-1 text-[11px] font-medium uppercase tracking-wider text-muted">{group.title}</p>}
        <ul>
          {group.items.map(({ label, href, icon: Icon, available, milestone }) => {
            const active = pathname !== null && (href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`));
            const inner = (
              <>
                <Icon aria-hidden="true" className="h-4 w-4 shrink-0" />
                {!collapsed && <span className="truncate">{label}</span>}
                {!collapsed && !available && <span className="ml-auto text-[10px] text-muted">{milestone}</span>}
              </>
            );
            const base = "flex items-center gap-3 rounded-lg px-2 py-1.5 text-sm";
            return (
              <li key={href}>
                {available ? (
                  <Link href={href} aria-current={active ? "page" : undefined}
                    className={cn(base, active ? "bg-glass-strong text-fg" : "text-muted hover:bg-glass-strong hover:text-fg")}
                    title={collapsed ? label : undefined}>
                    {inner}
                  </Link>
                ) : (
                  <span aria-disabled="true" className={cn(base, "cursor-not-allowed text-muted/60")}
                    title={`${label}: planned for ${milestone}`}>
                    {inner}
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      </div>
    ))}
    </>
  );
}

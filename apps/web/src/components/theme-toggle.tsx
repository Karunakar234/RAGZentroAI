"use client";

import { Moon, Sun } from "lucide-react";
import { useEffect, useSyncExternalStore } from "react";

import { Button } from "@/components/ui/button";

const STORAGE_KEY = "ragz-theme";

function subscribe(onChange: () => void) {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
  return () => observer.disconnect();
}

const isDark = () => document.documentElement.classList.contains("dark");

/** Switch between dark and light and remember the choice (also used by the command palette). */
export function toggleTheme() {
  const next = !isDark();
  document.documentElement.classList.toggle("dark", next);
  try {
    localStorage.setItem(STORAGE_KEY, next ? "dark" : "light");
  } catch {
    /* storage can be unavailable (private mode); the toggle still works for this page */
  }
}

export function ThemeToggle() {
  const dark = useSyncExternalStore(subscribe, isDark, () => true);

  // Restore the saved preference after hydration (dark is the server-rendered default).
  useEffect(() => {
    try {
      if (localStorage.getItem(STORAGE_KEY) === "light") document.documentElement.classList.remove("dark");
    } catch {
      /* storage unavailable: keep the default */
    }
  }, []);

  const toggle = toggleTheme;

  return (
    <Button variant="ghost" size="icon" onClick={toggle} aria-label={dark ? "Switch to light mode" : "Switch to dark mode"}>
      {dark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
    </Button>
  );
}

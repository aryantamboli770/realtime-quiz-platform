import { Moon, Sparkles, Sun, Trophy } from "lucide-react";
import { useState } from "react";
import type { ThemeMode } from "../lib/session";
import { ScoringRulesModal } from "./ScoringRulesModal";

interface HeaderProps {
  theme: ThemeMode;
  onToggleTheme: () => void;
  onNavigateHome: () => void;
}

export function Header({ theme, onToggleTheme, onNavigateHome }: HeaderProps) {
  const [rulesOpen, setRulesOpen] = useState(false);

  return (
    <>
      <header
        className="border-b px-4 py-3 sm:px-6"
        style={{
          backgroundColor: "var(--bg-surface)",
          borderColor: "var(--border-subtle)",
        }}
      >
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-4">
          <button
            type="button"
            onClick={onNavigateHome}
            className="inline-flex items-center gap-2 rounded-xl px-2 py-1 text-left font-bold tracking-tight transition hover:opacity-85"
            style={{ color: "var(--text-primary)" }}
          >
            <span
              className="inline-flex h-9 w-9 items-center justify-center rounded-xl text-white"
              style={{ backgroundColor: "var(--accent-primary)" }}
              aria-hidden="true"
            >
              <Sparkles className="h-5 w-5" />
            </span>
            <span className="text-xl font-extrabold">Quizzy</span>
          </button>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setRulesOpen(true)}
              aria-haspopup="dialog"
              aria-expanded={rulesOpen}
              className="inline-flex min-h-10 items-center gap-2 rounded-xl border px-3 py-2 text-sm font-semibold transition"
              style={{
                backgroundColor: "var(--bg-muted)",
                borderColor: "var(--border-subtle)",
                color: "var(--text-primary)",
              }}
            >
              <Trophy className="h-4 w-4" aria-hidden="true" />
              <span>Scoring</span>
            </button>

            <button
              type="button"
              onClick={onToggleTheme}
              aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              className="inline-flex min-h-10 items-center gap-2 rounded-xl border px-3 py-2 text-sm font-semibold transition"
              style={{
                backgroundColor: "var(--bg-muted)",
                borderColor: "var(--border-subtle)",
                color: "var(--text-primary)",
              }}
            >
              {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
              <span>{theme === "dark" ? "Light" : "Dark"}</span>
            </button>
          </div>
        </div>
      </header>
      <ScoringRulesModal open={rulesOpen} onClose={() => setRulesOpen(false)} />
    </>
  );
}

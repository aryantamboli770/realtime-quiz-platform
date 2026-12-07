import { Trophy, X } from "lucide-react";
import { useEffect } from "react";

interface ScoringRulesModalProps {
  open: boolean;
  onClose: () => void;
}

export function ScoringRulesModal({ open, onClose }: ScoringRulesModalProps) {
  useEffect(() => {
    if (!open) return;
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="scoring-rules-title"
        className="w-full max-w-md rounded-3xl border p-6 shadow-xl"
        style={{
          backgroundColor: "var(--bg-surface)",
          borderColor: "var(--border-subtle)",
          color: "var(--text-primary)",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <span
              className="inline-flex h-10 w-10 items-center justify-center rounded-xl text-white"
              style={{ backgroundColor: "var(--accent-primary)" }}
              aria-hidden="true"
            >
              <Trophy className="h-5 w-5" />
            </span>
            <h2 id="scoring-rules-title" className="text-xl font-black">
              How Scoring Works
            </h2>
          </div>

          <button
            type="button"
            onClick={onClose}
            aria-label="Close scoring rules"
            className="inline-flex h-10 w-10 items-center justify-center rounded-xl border transition"
            style={{
              backgroundColor: "var(--bg-muted)",
              borderColor: "var(--border-subtle)",
            }}
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <ul className="mt-5 space-y-3 text-sm leading-relaxed">
          <li
            className="rounded-2xl border p-3"
            style={{ backgroundColor: "var(--bg-canvas)", borderColor: "var(--border-subtle)" }}
          >
            <p className="font-extrabold">Correct answer: 500–1,000 pts</p>
            <p className="mt-0.5 text-xs" style={{ color: "var(--text-secondary)" }}>
              Earn <strong>500</strong> base points plus up to <strong>500</strong> speed-bonus
              points based on remaining time (<code>500 + round(500 × remaining / limit)</code>).
            </p>
          </li>

          <li
            className="rounded-2xl border p-3"
            style={{ backgroundColor: "var(--bg-canvas)", borderColor: "var(--border-subtle)" }}
          >
            <p className="font-extrabold">Wrong or skipped answer: 0 pts</p>
            <p className="mt-0.5 text-xs" style={{ color: "var(--text-secondary)" }}>
              No points are deducted for incorrect answers or timeouts.
            </p>
          </li>

          <li
            className="rounded-2xl border p-3"
            style={{ backgroundColor: "var(--bg-canvas)", borderColor: "var(--border-subtle)" }}
          >
            <p className="font-extrabold">Tie-breaker: fastest correct answers</p>
            <p className="mt-0.5 text-xs" style={{ color: "var(--text-secondary)" }}>
              Tied total scores rank by lowest cumulative time on{" "}
              <strong>correct answers only</strong> (wrong-answer times are ignored), then nickname.
            </p>
          </li>

          <li
            className="rounded-2xl border p-3"
            style={{ backgroundColor: "var(--bg-canvas)", borderColor: "var(--border-subtle)" }}
          >
            <p className="font-extrabold">Server-authoritative timing</p>
            <p className="mt-0.5 text-xs" style={{ color: "var(--text-secondary)" }}>
              Points and deadlines are calculated by the server when your answer is received, one
              submission per question.
            </p>
          </li>
        </ul>

        <button
          type="button"
          onClick={onClose}
          className="mt-5 inline-flex min-h-11 w-full items-center justify-center rounded-2xl bg-indigo-700 px-4 py-2.5 text-sm font-extrabold text-white transition hover:bg-indigo-800"
        >
          Got it
        </button>
      </div>
    </div>
  );
}

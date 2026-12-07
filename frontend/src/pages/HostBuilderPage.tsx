import { ArrowDown, ArrowUp, Plus, RotateCcw, Trash2 } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { StatusBanner } from "../components/StatusBanner";
import { ApiError, createRoom } from "../lib/api";
import { clearHostDraft, loadHostDraft, saveHostDraft, saveRoomSession } from "../lib/session";
import { validateQuizDraft } from "../lib/validation";
import type { QuizCreatePayload, QuizQuestionPayload } from "../types/protocol";

interface HostBuilderPageProps {
  onNavigate: (path: string) => void;
}

function makeDefaultQuestion(): QuizQuestionPayload {
  return {
    text: "",
    options: ["", ""],
    correct_index: 0,
    time_limit_sec: 20,
  };
}

function makeDefaultDraft(): QuizCreatePayload {
  return {
    title: "",
    questions: [makeDefaultQuestion()],
  };
}

interface TimeLimitInputProps {
  id: string;
  value: number;
  onChange: (nextValue: number) => void;
}

function TimeLimitInput({ id, value, onChange }: TimeLimitInputProps) {
  const [text, setText] = useState<string>(() => (value === 0 ? "" : String(value)));

  useEffect(() => {
    if (text === "" && value === 0) return;
    if (Number.parseInt(text, 10) !== value) {
      setText(value === 0 ? "" : String(value));
    }
  }, [value, text]);

  return (
    <input
      id={id}
      type="text"
      inputMode="numeric"
      pattern="[0-9]*"
      value={text}
      onChange={(e) => {
        const digitsOnly = e.target.value.replace(/\D+/g, "");
        const normalized = digitsOnly.replace(/^0+(?=\d)/, "");
        setText(normalized);
        onChange(normalized === "" ? 0 : Number.parseInt(normalized, 10));
      }}
      placeholder="5-120"
      className="mt-1 w-32 rounded-xl border px-3 py-2 text-base font-bold tabular-nums"
      style={{ backgroundColor: "var(--bg-canvas)", borderColor: "var(--border-subtle)" }}
    />
  );
}

export function HostBuilderPage({ onNavigate }: HostBuilderPageProps) {
  const [draft, setDraft] = useState<QuizCreatePayload>(() => loadHostDraft() ?? makeDefaultDraft());
  const [validationErrors, setValidationErrors] = useState<string[]>([]);
  const [apiError, setApiError] = useState<string | null>(null);
  const [retryAfterSec, setRetryAfterSec] = useState<number | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    saveHostDraft(draft);
  }, [draft]);

  useEffect(() => {
    if (retryAfterSec === null || retryAfterSec <= 0) return;
    const id = window.setInterval(() => {
      setRetryAfterSec((s) => (s && s > 1 ? s - 1 : null));
    }, 1000);
    return () => window.clearInterval(id);
  }, [retryAfterSec]);

  function updateQuestion(idx: number, nextQ: QuizQuestionPayload) {
    setDraft((prev) => ({
      ...prev,
      questions: prev.questions.map((q, i) => (i === idx ? nextQ : q)),
    }));
  }

  function addQuestion() {
    if (draft.questions.length >= 50) return;
    setDraft((prev) => ({
      ...prev,
      questions: [...prev.questions, makeDefaultQuestion()],
    }));
  }

  function removeQuestion(idx: number) {
    if (draft.questions.length <= 1) return;
    setDraft((prev) => ({
      ...prev,
      questions: prev.questions.filter((_, i) => i !== idx),
    }));
  }

  function moveQuestion(idx: number, delta: -1 | 1) {
    const target = idx + delta;
    if (target < 0 || target >= draft.questions.length) return;
    setDraft((prev) => {
      const next = [...prev.questions];
      const [item] = next.splice(idx, 1);
      next.splice(target, 0, item);
      return { ...prev, questions: next };
    });
  }

  function addOption(qIdx: number) {
    const q = draft.questions[qIdx];
    if (q.options.length >= 6) return;
    updateQuestion(qIdx, { ...q, options: [...q.options, ""] });
  }

  function removeOption(qIdx: number, optIdx: number) {
    const q = draft.questions[qIdx];
    if (q.options.length <= 2) return;
    const nextOptions = q.options.filter((_, i) => i !== optIdx);
    let nextCorrect = q.correct_index;
    if (q.correct_index === optIdx) {
      nextCorrect = 0;
    } else if (q.correct_index > optIdx) {
      nextCorrect = q.correct_index - 1;
    }
    updateQuestion(qIdx, {
      ...q,
      options: nextOptions,
      correct_index: nextCorrect,
    });
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setApiError(null);
    setRetryAfterSec(null);

    const trimmedPayload: QuizCreatePayload = {
      title: draft.title.trim(),
      questions: draft.questions.map((q) => ({
        ...q,
        text: q.text.trim(),
        options: q.options.map((o) => o.trim()),
      })),
    };

    const errs = validateQuizDraft(trimmedPayload);
    if (errs.length > 0) {
      setValidationErrors(errs);
      return;
    }
    setValidationErrors([]);

    setSubmitting(true);
    try {
      const res = await createRoom(trimmedPayload);
      saveRoomSession({
        roomCode: res.code,
        role: "host",
        token: res.host_token,
      });
      clearHostDraft();
      onNavigate(`/host/${res.code}`);
    } catch (err) {
      if (err instanceof ApiError) {
        setApiError(err.message);
        if (err.retryAfterSec) setRetryAfterSec(err.retryAfterSec);
      } else {
        setApiError("Unable to create room right now.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="mx-auto max-w-3xl px-4 py-8 sm:px-6">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-3xl font-black">Build Your Quiz</h1>
          <p className="text-sm" style={{ color: "var(--text-secondary)" }}>
            1–50 questions, 2–6 options each, 5–120s timer. Draft auto-saves in this tab.
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            const fresh = makeDefaultDraft();
            setDraft(fresh);
            saveHostDraft(fresh);
            setValidationErrors([]);
          }}
          className="inline-flex min-h-10 items-center gap-2 rounded-xl border px-3 py-2 text-sm font-semibold"
          style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
        >
          <RotateCcw className="h-4 w-4" aria-hidden="true" />
          <span>Reset draft</span>
        </button>
      </div>

      <form onSubmit={handleSubmit} className="space-y-6" noValidate>
        <section
          className="rounded-3xl border p-5"
          style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
        >
          <label htmlFor="quiz-title" className="block text-sm font-bold">
            Quiz Title (max 120 chars)
          </label>
          <input
            id="quiz-title"
            type="text"
            maxLength={120}
            value={draft.title}
            onChange={(e) => setDraft((prev) => ({ ...prev, title: e.target.value }))}
            placeholder="e.g. Week 4 Computer Networks Review"
            className="mt-1.5 w-full rounded-xl border px-4 py-3 text-base font-semibold"
            style={{ backgroundColor: "var(--bg-canvas)", borderColor: "var(--border-subtle)" }}
          />
        </section>

        {draft.questions.map((q, qIdx) => (
          <section
            key={qIdx}
            className="space-y-4 rounded-3xl border p-5"
            style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-lg font-extrabold">Question {qIdx + 1}</h2>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  aria-label={`Move question ${qIdx + 1} up`}
                  disabled={qIdx === 0}
                  onClick={() => moveQuestion(qIdx, -1)}
                  className="inline-flex min-h-9 min-w-9 items-center justify-center rounded-xl border disabled:opacity-40"
                  style={{ borderColor: "var(--border-subtle)" }}
                >
                  <ArrowUp className="h-4 w-4" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  aria-label={`Move question ${qIdx + 1} down`}
                  disabled={qIdx === draft.questions.length - 1}
                  onClick={() => moveQuestion(qIdx, 1)}
                  className="inline-flex min-h-9 min-w-9 items-center justify-center rounded-xl border disabled:opacity-40"
                  style={{ borderColor: "var(--border-subtle)" }}
                >
                  <ArrowDown className="h-4 w-4" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  aria-label={`Remove question ${qIdx + 1}`}
                  disabled={draft.questions.length <= 1}
                  onClick={() => removeQuestion(qIdx)}
                  className="inline-flex min-h-9 min-w-9 items-center justify-center rounded-xl border text-rose-600 disabled:opacity-40"
                  style={{ borderColor: "var(--border-subtle)" }}
                >
                  <Trash2 className="h-4 w-4" aria-hidden="true" />
                </button>
              </div>
            </div>

            <div>
              <label htmlFor={`q-${qIdx}-text`} className="block text-sm font-bold">
                Question Text (max 300 chars)
              </label>
              <textarea
                id={`q-${qIdx}-text`}
                rows={2}
                maxLength={300}
                value={q.text}
                onChange={(e) => updateQuestion(qIdx, { ...q, text: e.target.value })}
                placeholder="Ask a clear question..."
                className="mt-1 w-full rounded-xl border px-4 py-2.5 text-base"
                style={{ backgroundColor: "var(--bg-canvas)", borderColor: "var(--border-subtle)" }}
              />
            </div>

            <div>
              <label htmlFor={`q-${qIdx}-time`} className="block text-sm font-bold">
                Time Limit (5–120 seconds)
              </label>
              <TimeLimitInput
                id={`q-${qIdx}-time`}
                value={q.time_limit_sec}
                onChange={(nextTime) =>
                  updateQuestion(qIdx, {
                    ...q,
                    time_limit_sec: nextTime,
                  })
                }
              />
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-sm font-bold">Options (select the single correct answer)</span>
                <button
                  type="button"
                  disabled={q.options.length >= 6}
                  onClick={() => addOption(qIdx)}
                  className="inline-flex min-h-9 items-center gap-1 rounded-xl border px-3 py-1 text-xs font-bold disabled:opacity-40"
                  style={{ borderColor: "var(--border-subtle)" }}
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Add Option</span>
                </button>
              </div>

              {q.options.map((opt, optIdx) => (
                <div key={optIdx} className="flex items-center gap-2">
                  <input
                    type="radio"
                    name={`correct-${qIdx}`}
                    aria-label={`Mark question ${qIdx + 1} option ${optIdx + 1} as correct`}
                    checked={q.correct_index === optIdx}
                    onChange={() => updateQuestion(qIdx, { ...q, correct_index: optIdx })}
                    className="h-5 w-5 accent-indigo-700"
                  />
                  <input
                    type="text"
                    maxLength={120}
                    aria-label={`Question ${qIdx + 1} option ${optIdx + 1}`}
                    value={opt}
                    onChange={(e) => {
                      const nextOpts = q.options.map((v, i) => (i === optIdx ? e.target.value : v));
                      updateQuestion(qIdx, { ...q, options: nextOpts });
                    }}
                    placeholder={`Option ${optIdx + 1}`}
                    className="flex-1 rounded-xl border px-3 py-2 text-sm font-medium"
                    style={{ backgroundColor: "var(--bg-canvas)", borderColor: "var(--border-subtle)" }}
                  />
                  <button
                    type="button"
                    aria-label={`Remove question ${qIdx + 1} option ${optIdx + 1}`}
                    disabled={q.options.length <= 2}
                    onClick={() => removeOption(qIdx, optIdx)}
                    className="inline-flex min-h-9 min-w-9 items-center justify-center rounded-xl border text-rose-600 disabled:opacity-40"
                    style={{ borderColor: "var(--border-subtle)" }}
                  >
                    <Trash2 className="h-4 w-4" aria-hidden="true" />
                  </button>
                </div>
              ))}
            </div>
          </section>
        ))}

        <div className="flex flex-wrap items-center justify-between gap-3">
          <button
            type="button"
            disabled={draft.questions.length >= 50}
            onClick={addQuestion}
            className="inline-flex min-h-12 items-center gap-2 rounded-2xl border px-4 py-2 text-sm font-bold disabled:opacity-40"
            style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            <span>Add Question ({draft.questions.length}/50)</span>
          </button>

          <button
            type="submit"
            disabled={submitting || Boolean(retryAfterSec)}
            className="inline-flex min-h-14 items-center justify-center rounded-2xl bg-indigo-700 px-8 py-3 text-base font-extrabold text-white transition hover:bg-indigo-800 disabled:opacity-60"
          >
            {submitting ? "Creating Room..." : "Create Room"}
          </button>
        </div>

        {validationErrors.length > 0 ? (
          <div
            role="alert"
            className="rounded-2xl border-2 border-rose-700 bg-rose-50 p-4 text-sm text-rose-950 dark:border-rose-400 dark:bg-rose-950/60 dark:text-rose-100"
          >
            <p className="font-bold">Please fix these quiz errors:</p>
            <ul className="mt-1 list-disc pl-5">
              {validationErrors.map((err, i) => (
                <li key={i}>{err}</li>
              ))}
            </ul>
          </div>
        ) : null}

        {apiError ? (
          <StatusBanner
            variant="error"
            title="Could not create room"
            message={retryAfterSec ? `${apiError} Try again in ${retryAfterSec}s.` : apiError}
          />
        ) : null}
      </form>
    </main>
  );
}

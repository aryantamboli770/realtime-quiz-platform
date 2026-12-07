import { CheckCircle2, Play, SkipForward, StopCircle, Users, XCircle } from "lucide-react";
import { CountdownRing } from "../components/CountdownRing";
import { LeaderboardTable } from "../components/LeaderboardTable";
import { OPTION_VISUALS, OptionShape } from "../components/OptionBadge";
import { QrJoinCard } from "../components/QrJoinCard";
import { StatusBanner } from "../components/StatusBanner";
import { loadRoomSession } from "../lib/session";
import { useRoomSocket } from "../lib/useRoomSocket";

interface HostRoomPageProps {
  roomCode: string;
  onNavigate: (path: string) => void;
}

export function HostRoomPage({ roomCode, onNavigate }: HostRoomPageProps) {
  const session = loadRoomSession(roomCode);
  const token = session?.role === "host" ? session.token : null;
  const { state, sendAction, announce, reconnectNow } = useRoomSocket(roomCode, token);

  if (!token) {
    return (
      <main className="mx-auto max-w-xl px-4 py-10">
        <StatusBanner
          variant="error"
          title={state.tokenCleared ? "Room session ended" : "No host session found"}
          message={
            state.closeDecision?.reason ??
            "Host credentials live only in this tab's session. Create a new quiz to host a room."
          }
          actionLabel="Build a Quiz"
          onAction={() => onNavigate("/host")}
        />
      </main>
    );
  }

  return (
    <main className="mx-auto max-w-5xl space-y-6 px-4 py-6 sm:px-6">
      {/* Screen-reader polite state announcer (never ticks every second) */}
      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {state.liveAnnouncement}
      </div>

      {state.phase === "connecting" ? (
        <StatusBanner variant="info" title="Connecting to room..." message={`Authenticating host for ${roomCode}.`} />
      ) : null}

      {state.phase === "reconnecting" ? (
        <StatusBanner
          variant="warning"
          title="Reconnecting..."
          message={state.closeDecision?.reason ?? "Connection interrupted. Restoring host control..."}
        />
      ) : null}

      {(state.phase === "closed" || state.phase === "failed") && state.closeDecision ? (
        <StatusBanner
          variant="error"
          title="Connection closed"
          message={state.closeDecision.reason}
          actionLabel={state.closeDecision.code === 4002 || state.closeDecision.code === 4008 ? undefined : "Retry"}
          onAction={reconnectNow}
        />
      ) : null}

      {state.lastError ? (
        <StatusBanner
          variant="error"
          title={state.lastError.code}
          message={state.lastError.message}
        />
      ) : null}

      {state.status === "LOBBY" ? (
        <div className="grid gap-6 lg:grid-cols-[320px_1fr]">
          <QrJoinCard roomCode={roomCode} />

          <section
            className="flex flex-col justify-between rounded-3xl border p-6"
            style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <div>
              <div className="flex items-center justify-between gap-2">
                <h1 className="inline-flex items-center gap-2 text-2xl font-black">
                  <Users className="h-6 w-6" aria-hidden="true" />
                  <span>Players Joined ({state.players.length})</span>
                </h1>
              </div>

              {state.players.length === 0 ? (
                <p
                  className="mt-6 rounded-2xl border border-dashed p-6 text-center text-sm"
                  style={{ borderColor: "var(--border-subtle)", color: "var(--text-secondary)" }}
                >
                  Waiting for players to join using code <strong>{roomCode}</strong>...
                </p>
              ) : (
                <ul className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-2">
                  {state.players.map((p) => (
                    <li
                      key={p.player_id}
                      className="flex items-center justify-between rounded-xl border px-3 py-2.5"
                      style={{ backgroundColor: "var(--bg-canvas)", borderColor: "var(--border-subtle)" }}
                    >
                      <span className="truncate font-bold">{p.nickname}</span>
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-xs font-bold ${
                          p.connected
                            ? "bg-emerald-100 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200"
                            : "bg-slate-200 text-slate-700 dark:bg-slate-800 dark:text-slate-300"
                        }`}
                      >
                        {p.connected ? "Connected" : "Disconnected"}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="mt-6 flex flex-wrap gap-3">
              <button
                type="button"
                disabled={state.players.length === 0 || state.phase !== "connected"}
                onClick={() => sendAction({ type: "start_game" })}
                className="inline-flex min-h-14 flex-1 items-center justify-center gap-2 rounded-2xl bg-indigo-700 px-6 py-3 text-base font-extrabold text-white transition hover:bg-indigo-800 disabled:opacity-50"
              >
                <Play className="h-5 w-5" aria-hidden="true" />
                <span>Start Game</span>
              </button>
              <button
                type="button"
                disabled={state.phase !== "connected"}
                onClick={() => sendAction({ type: "end_game" })}
                className="inline-flex min-h-14 items-center justify-center gap-2 rounded-2xl border px-5 py-3 text-sm font-bold text-rose-700 dark:text-rose-400"
                style={{ borderColor: "var(--border-subtle)" }}
              >
                <XCircle className="h-5 w-5" aria-hidden="true" />
                <span>End Room</span>
              </button>
            </div>
          </section>
        </div>
      ) : null}

      {state.status === "QUESTION_OPEN" && state.currentQuestion ? (
        <section
          className="space-y-5 rounded-3xl border p-6"
          style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
        >
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="flex flex-wrap items-center gap-3">
              <span className="rounded-full bg-indigo-100 px-3 py-1 text-xs font-extrabold text-indigo-900 dark:bg-indigo-950 dark:text-indigo-200">
                Question {state.currentQuestion.question_index + 1} / {state.currentQuestion.total_questions}
              </span>
              <span
                data-testid="host-answer-count"
                className="rounded-full bg-teal-100 px-3 py-1 text-xs font-extrabold text-teal-900 dark:bg-teal-950 dark:text-teal-200"
              >
                {state.answeredCount} / {state.totalPlayers} answered
              </span>
            </div>

            <CountdownRing
              totalSeconds={state.currentQuestion.time_limit_sec}
              remainingMs={state.currentQuestion.remaining_ms}
              questionKey={state.questionKey}
              onClosingSoon={() => announce("5 seconds remaining.")}
            />
          </div>

          <h1 className="text-2xl font-black sm:text-3xl">{state.currentQuestion.text}</h1>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {state.currentQuestion.options.map((opt, idx) => {
              const visual = OPTION_VISUALS[idx % OPTION_VISUALS.length];
              return (
                <div
                  key={idx}
                  className={`flex min-h-14 items-center gap-3 rounded-2xl border-2 px-4 py-3 font-bold ${visual.bgClass} ${visual.borderClass}`}
                >
                  <OptionShape index={idx} />
                  <span className="text-sm opacity-90">{visual.label}.</span>
                  <span className="text-base">{opt}</span>
                </div>
              );
            })}
          </div>

          <div className="flex flex-wrap gap-3 pt-2">
            <button
              type="button"
              onClick={() => sendAction({ type: "close_question" })}
              className="inline-flex min-h-14 items-center justify-center gap-2 rounded-2xl bg-amber-700 px-6 py-3 text-base font-extrabold text-white hover:bg-amber-800"
            >
              <StopCircle className="h-5 w-5" aria-hidden="true" />
              <span>Close Question Now</span>
            </button>
            <button
              type="button"
              onClick={() => sendAction({ type: "end_game" })}
              className="inline-flex min-h-14 items-center justify-center gap-2 rounded-2xl border px-5 py-3 text-sm font-bold text-rose-700 dark:text-rose-400"
              style={{ borderColor: "var(--border-subtle)" }}
            >
              <span>End Game Early</span>
            </button>
          </div>
        </section>
      ) : null}

      {state.status === "QUESTION_CLOSED" ? (
        <section className="space-y-6">
          <div
            className="rounded-3xl border p-6"
            style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h1 className="text-2xl font-black">Question {state.currentQuestionIndex + 1} Reveal</h1>
                {state.revealedCorrectIndex !== null ? (
                  <p className="mt-1 inline-flex items-center gap-2 text-base font-bold text-emerald-700 dark:text-emerald-400">
                    <CheckCircle2 className="h-5 w-5" aria-hidden="true" />
                    <span>
                      Correct Option: {OPTION_VISUALS[state.revealedCorrectIndex % OPTION_VISUALS.length].label}
                      {state.currentQuestion?.options[state.revealedCorrectIndex]
                        ? ` — ${state.currentQuestion.options[state.revealedCorrectIndex]}`
                        : ""}
                    </span>
                  </p>
                ) : null}
              </div>

              <div className="flex flex-wrap gap-3">
                <button
                  type="button"
                  onClick={() => sendAction({ type: "next_question" })}
                  className="inline-flex min-h-14 items-center gap-2 rounded-2xl bg-indigo-700 px-6 py-3 text-base font-extrabold text-white hover:bg-indigo-800"
                >
                  <span>
                    {state.currentQuestionIndex + 1 >= state.totalQuestions
                      ? "Show Final Podium"
                      : "Next Question"}
                  </span>
                  <SkipForward className="h-5 w-5" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  onClick={() => sendAction({ type: "end_game" })}
                  className="inline-flex min-h-14 items-center rounded-2xl border px-5 py-3 text-sm font-bold text-rose-700 dark:text-rose-400"
                  style={{ borderColor: "var(--border-subtle)" }}
                >
                  End Game
                </button>
              </div>
            </div>
          </div>

          <LeaderboardTable entries={state.leaderboard} />
        </section>
      ) : null}

      {state.status === "FINISHED" ? (
        <section className="space-y-6">
          <div
            className="rounded-3xl border p-6 text-center"
            style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <h1 className="text-3xl font-black">Final Results</h1>
            <p className="mt-1 text-sm" style={{ color: "var(--text-secondary)" }}>
              {state.finishedReason === "host_ended"
                ? "Host ended the quiz early."
                : state.finishedReason === "host_left"
                ? "Game closed because the host did not reconnect in time."
                : "All questions completed!"}
            </p>
            <button
              type="button"
              onClick={() => onNavigate("/host")}
              className="mt-4 inline-flex min-h-12 items-center rounded-2xl bg-indigo-700 px-6 py-2.5 text-sm font-extrabold text-white hover:bg-indigo-800"
            >
              Host Another Quiz
            </button>
          </div>
          <LeaderboardTable entries={state.leaderboard} showPodium />
        </section>
      ) : null}
    </main>
  );
}

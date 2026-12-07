import { CheckCircle2, Clock, Lock } from "lucide-react";
import { useEffect, useState } from "react";
import { CountdownRing } from "../components/CountdownRing";
import { LeaderboardTable } from "../components/LeaderboardTable";
import { OPTION_VISUALS, OptionShape } from "../components/OptionBadge";
import { StatusBanner } from "../components/StatusBanner";
import { loadRoomSession } from "../lib/session";
import { useRoomSocket } from "../lib/useRoomSocket";

interface PlayerRoomPageProps {
  roomCode: string;
  onNavigate: (path: string) => void;
}

export function PlayerRoomPage({ roomCode, onNavigate }: PlayerRoomPageProps) {
  const session = loadRoomSession(roomCode);
  const token = session?.role === "player" ? session.token : null;
  const playerId = session?.playerId ?? null;
  const nickname = session?.nickname ?? "Player";
  const { state, sendAction, announce, reconnectNow } = useRoomSocket(roomCode, token);
  const [selectedOption, setSelectedOption] = useState<number | null>(null);

  useEffect(() => {
    setSelectedOption(null);
  }, [state.currentQuestionIndex]);

  if (!token) {
    return (
      <main className="mx-auto max-w-md px-4 py-10">
        <StatusBanner
          variant="error"
          title={state.tokenCleared ? "Session no longer valid" : "Join required"}
          message={
            state.closeDecision?.reason ??
            "Enter your nickname to join this room."
          }
          actionLabel="Join Room"
          onAction={() => onNavigate(`/join?code=${encodeURIComponent(roomCode)}`)}
        />
      </main>
    );
  }

  const myResult = state.closedInfo?.player_results.find((r) => r.player_id === playerId);
  const myRankEntry = state.leaderboard.find((e) => e.player_id === playerId);

  return (
    <main className="mx-auto max-w-xl space-y-5 px-4 py-6">
      {/* Screen-reader polite state announcer (never ticks every second) */}
      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {state.liveAnnouncement}
      </div>

      <div className="flex items-center justify-between text-sm font-bold" style={{ color: "var(--text-secondary)" }}>
        <span>Room {roomCode}</span>
        <span>Playing as {nickname}</span>
      </div>

      {state.phase === "connecting" ? (
        <StatusBanner variant="info" title="Connecting..." message="Joining room live stream..." />
      ) : null}

      {state.phase === "reconnecting" ? (
        <StatusBanner
          variant="warning"
          title="Reconnecting..."
          message={state.closeDecision?.reason ?? "Connection dropped. Rejoining..."}
        />
      ) : null}

      {!state.hostConnected && state.status !== "FINISHED" ? (
        <StatusBanner
          variant="warning"
          title="Host disconnected"
          message="Waiting for the host to reconnect. Current question timing continues."
        />
      ) : null}

      {(state.phase === "closed" || state.phase === "failed") && state.closeDecision ? (
        <StatusBanner
          variant="error"
          title="Disconnected"
          message={state.closeDecision.reason}
          actionLabel={
            state.closeDecision.code === 4002 || state.closeDecision.code === 4008
              ? undefined
              : state.closeDecision.clearToken
              ? "Rejoin Room"
              : "Retry"
          }
          onAction={() => {
            if (state.closeDecision?.clearToken) {
              onNavigate(`/join?code=${encodeURIComponent(roomCode)}`);
            } else {
              reconnectNow();
            }
          }}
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
        <section
          className="rounded-3xl border p-6 text-center"
          style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
        >
          <Clock className="mx-auto h-10 w-10 text-indigo-600" aria-hidden="true" />
          <h1 className="mt-3 text-2xl font-black">You&apos;re in!</h1>
          <p className="mt-1 text-sm" style={{ color: "var(--text-secondary)" }}>
            Waiting for the host to start the quiz ({state.players.length} players in lobby).
          </p>
        </section>
      ) : null}

      {state.status === "QUESTION_OPEN" && state.currentQuestion ? (
        <section
          className="space-y-5 rounded-3xl border p-5"
          style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
        >
          <div className="flex items-center justify-between gap-3">
            <span className="rounded-full bg-indigo-100 px-3 py-1 text-xs font-extrabold text-indigo-900 dark:bg-indigo-950 dark:text-indigo-200">
              Question {state.currentQuestion.question_index + 1} / {state.currentQuestion.total_questions}
            </span>
            <CountdownRing
              totalSeconds={state.currentQuestion.time_limit_sec}
              remainingMs={state.currentQuestion.remaining_ms}
              questionKey={state.questionKey}
              onClosingSoon={() => announce("5 seconds remaining.")}
            />
          </div>

          <h1 className="text-xl font-black sm:text-2xl">{state.currentQuestion.text}</h1>

          {state.hasAnswered ? (
            <div
              role="status"
              className="flex items-center gap-3 rounded-2xl border-2 border-emerald-700 bg-emerald-50 p-4 text-emerald-950 dark:border-emerald-400 dark:bg-emerald-950/60 dark:text-emerald-100"
            >
              <Lock className="h-5 w-5 shrink-0" aria-hidden="true" />
              <div>
                <p className="font-extrabold">Answer locked in!</p>
                <p className="text-sm opacity-90">Waiting for other players and reveal...</p>
              </div>
            </div>
          ) : null}

          <div className="grid grid-cols-1 gap-3">
            {state.currentQuestion.options.map((opt, idx) => {
              const visual = OPTION_VISUALS[idx % OPTION_VISUALS.length];
              const locked = state.hasAnswered || state.submittingAnswer;
              const isSelected = selectedOption === idx;
              return (
                <button
                  key={idx}
                  type="button"
                  disabled={locked}
                  onClick={() => {
                    if (locked || !state.currentQuestion) return;
                    setSelectedOption(idx);
                    sendAction({
                      type: "submit_answer",
                      question_index: state.currentQuestion.question_index,
                      option_index: idx,
                    });
                  }}
                  className={`flex min-h-14 w-full items-center gap-3 rounded-2xl border-2 px-4 py-3.5 text-left font-bold transition ${
                    visual.bgClass
                  } ${visual.borderClass} ${
                    locked ? (isSelected ? "ring-4 ring-amber-400 opacity-95" : "opacity-55") : ""
                  }`}
                >
                  <OptionShape index={idx} />
                  <span className="text-sm opacity-90">{visual.label}.</span>
                  <span className="text-base">{opt}</span>
                </button>
              );
            })}
          </div>
        </section>
      ) : null}

      {state.status === "QUESTION_CLOSED" ? (
        <section className="space-y-5">
          <div
            className="rounded-3xl border p-6"
            style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <h1 className="text-2xl font-black">Question {state.currentQuestionIndex + 1} Result</h1>
            {state.revealedCorrectIndex !== null ? (
              <p className="mt-2 inline-flex items-center gap-2 text-base font-bold text-emerald-700 dark:text-emerald-400">
                <CheckCircle2 className="h-5 w-5" aria-hidden="true" />
                <span>
                  Correct answer: {OPTION_VISUALS[state.revealedCorrectIndex % OPTION_VISUALS.length].label}
                  {state.currentQuestion?.options[state.revealedCorrectIndex]
                    ? ` — ${state.currentQuestion.options[state.revealedCorrectIndex]}`
                    : ""}
                </span>
              </p>
            ) : null}

            <div className="mt-4 grid grid-cols-2 gap-3">
              <div className="rounded-2xl border p-3" style={{ borderColor: "var(--border-subtle)" }}>
                <p className="text-xs font-bold uppercase" style={{ color: "var(--text-secondary)" }}>
                  This Question
                </p>
                <p className="text-2xl font-black tabular-nums">
                  +{myResult?.points_awarded ?? 0} pts
                </p>
              </div>
              <div className="rounded-2xl border p-3" style={{ borderColor: "var(--border-subtle)" }}>
                <p className="text-xs font-bold uppercase" style={{ color: "var(--text-secondary)" }}>
                  Your Rank
                </p>
                <p className="text-2xl font-black tabular-nums">
                  {myRankEntry ? `#${myRankEntry.rank} (${myRankEntry.score} pts)` : "—"}
                </p>
              </div>
            </div>
          </div>

          <LeaderboardTable entries={state.leaderboard} highlightPlayerId={playerId} />
        </section>
      ) : null}

      {state.status === "FINISHED" ? (
        <section className="space-y-5">
          <div
            className="rounded-3xl border p-6 text-center"
            style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
          >
            <h1 className="text-3xl font-black">Game Over</h1>
            <p className="mt-1 text-sm" style={{ color: "var(--text-secondary)" }}>
              {state.finishedReason === "host_left"
                ? "The host left and did not reconnect within the grace window."
                : state.finishedReason === "host_ended"
                ? "The host ended the quiz."
                : "Thanks for playing Quizzy!"}
            </p>
            {myRankEntry ? (
              <p className="mt-3 text-xl font-black text-indigo-700 dark:text-indigo-300">
                Final Rank: #{myRankEntry.rank} — {myRankEntry.score} pts
              </p>
            ) : null}
            <button
              type="button"
              onClick={() => onNavigate("/")}
              className="mt-4 inline-flex min-h-12 items-center rounded-2xl bg-indigo-700 px-6 py-2.5 text-sm font-extrabold text-white hover:bg-indigo-800"
            >
              Play Again
            </button>
          </div>
          <LeaderboardTable entries={state.leaderboard} highlightPlayerId={playerId} showPodium />
        </section>
      ) : null}
    </main>
  );
}

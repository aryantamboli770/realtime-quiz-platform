import { ArrowRight, Play, Users } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { StatusBanner } from "../components/StatusBanner";
import { ApiError, joinRoom } from "../lib/api";
import { saveRoomSession } from "../lib/session";
import { normalizeRoomCode, validateNickname, validateRoomCode } from "../lib/validation";

interface LandingPageProps {
  onNavigate: (path: string) => void;
}

export function LandingPage({ onNavigate }: LandingPageProps) {
  const [codeInput, setCodeInput] = useState("");
  const [nicknameInput, setNicknameInput] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [retryAfterSec, setRetryAfterSec] = useState<number | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (retryAfterSec === null || retryAfterSec <= 0) return;
    const id = window.setInterval(() => {
      setRetryAfterSec((s) => (s && s > 1 ? s - 1 : null));
    }, 1000);
    return () => window.clearInterval(id);
  }, [retryAfterSec]);

  async function handleJoinSubmit(e: FormEvent) {
    e.preventDefault();
    setErrorMsg(null);
    setRetryAfterSec(null);

    const cleanCode = normalizeRoomCode(codeInput);
    const codeErr = validateRoomCode(cleanCode);
    if (codeErr) {
      setErrorMsg(codeErr);
      return;
    }

    const nickErr = validateNickname(nicknameInput);
    if (nickErr) {
      setErrorMsg(nickErr);
      return;
    }

    setSubmitting(true);
    try {
      const res = await joinRoom(cleanCode, nicknameInput.normalize("NFKC").trim());
      saveRoomSession({
        roomCode: res.code,
        role: "player",
        token: res.player_token,
        playerId: res.player_id,
        nickname: res.nickname,
      });
      onNavigate(`/play/${res.code}`);
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMsg(err.message);
        if (err.retryAfterSec) setRetryAfterSec(err.retryAfterSec);
      } else {
        setErrorMsg("Unable to join room right now.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="mx-auto max-w-4xl px-4 py-8 sm:px-6">
      <section className="mb-8 text-center">
        <span className="inline-block rounded-full bg-indigo-100 px-3 py-1 text-xs font-extrabold uppercase tracking-wider text-indigo-900 dark:bg-indigo-950 dark:text-indigo-200">
          Real-Time Classroom & Team Quiz
        </span>
        <h1 className="mt-3 text-4xl font-black tracking-tight sm:text-5xl">
          Fast, fair live quizzes for any room.
        </h1>
        <p className="mx-auto mt-3 max-w-xl text-base" style={{ color: "var(--text-secondary)" }}>
          Create a quiz in seconds or enter a 6-character room code to play together with server-authoritative timing.
        </p>
      </section>

      <div className="grid gap-6 md:grid-cols-2">
        <section
          className="flex flex-col justify-between rounded-3xl border p-6 shadow-sm"
          style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
        >
          <div>
            <div className="mb-4 inline-flex h-12 w-12 items-center justify-center rounded-2xl bg-indigo-700 text-white">
              <Play className="h-6 w-6" aria-hidden="true" />
            </div>
            <h2 className="text-2xl font-extrabold">Host a quiz</h2>
            <p className="mt-2 text-sm" style={{ color: "var(--text-secondary)" }}>
              Build 1–50 questions, share a room code or QR code, and control the pace live with an instant leaderboard.
            </p>
          </div>
          <button
            type="button"
            onClick={() => onNavigate("/host")}
            className="mt-6 inline-flex min-h-14 w-full items-center justify-center gap-2 rounded-2xl bg-indigo-700 px-5 py-3 text-base font-extrabold text-white transition hover:bg-indigo-800"
          >
            <span>Create a Quiz Room</span>
            <ArrowRight className="h-5 w-5" aria-hidden="true" />
          </button>
        </section>

        <section
          className="rounded-3xl border p-6 shadow-sm"
          style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
        >
          <div className="mb-4 inline-flex h-12 w-12 items-center justify-center rounded-2xl bg-teal-700 text-white">
            <Users className="h-6 w-6" aria-hidden="true" />
          </div>
          <h2 className="text-2xl font-extrabold">Join a quiz</h2>
          <p className="mt-1 text-sm" style={{ color: "var(--text-secondary)" }}>
            No account needed — enter your room code and pick a nickname.
          </p>

          <form onSubmit={handleJoinSubmit} className="mt-4 space-y-4" noValidate>
            <div>
              <label htmlFor="landing-room-code" className="block text-sm font-bold">
                6-Character Room Code
              </label>
              <input
                id="landing-room-code"
                type="text"
                maxLength={6}
                autoCapitalize="characters"
                autoComplete="off"
                placeholder="e.g. ABC234"
                value={codeInput}
                onChange={(e) => setCodeInput(normalizeRoomCode(e.target.value))}
                className="mt-1 w-full rounded-xl border px-4 py-3 font-mono text-lg font-bold tracking-widest uppercase"
                style={{
                  backgroundColor: "var(--bg-canvas)",
                  borderColor: "var(--border-subtle)",
                }}
              />
            </div>

            <div>
              <label htmlFor="landing-nickname" className="block text-sm font-bold">
                Nickname (1–20 chars)
              </label>
              <input
                id="landing-nickname"
                type="text"
                maxLength={20}
                autoComplete="nickname"
                placeholder="Your display name"
                value={nicknameInput}
                onChange={(e) => setNicknameInput(e.target.value)}
                className="mt-1 w-full rounded-xl border px-4 py-3 text-base font-semibold"
                style={{
                  backgroundColor: "var(--bg-canvas)",
                  borderColor: "var(--border-subtle)",
                }}
              />
            </div>

            {errorMsg ? (
              <StatusBanner
                variant="error"
                title="Cannot join room"
                message={
                  retryAfterSec
                    ? `${errorMsg} Try again in ${retryAfterSec}s.`
                    : errorMsg
                }
              />
            ) : null}

            <button
              type="submit"
              disabled={submitting || Boolean(retryAfterSec)}
              className="inline-flex min-h-14 w-full items-center justify-center gap-2 rounded-2xl bg-teal-700 px-5 py-3 text-base font-extrabold text-white transition hover:bg-teal-800 disabled:opacity-60"
            >
              <span>{submitting ? "Joining..." : "Join Room"}</span>
            </button>
          </form>
        </section>
      </div>
    </main>
  );
}

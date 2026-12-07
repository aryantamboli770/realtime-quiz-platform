import { ArrowLeft } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { StatusBanner } from "../components/StatusBanner";
import { ApiError, getPublicRoom, joinRoom } from "../lib/api";
import { loadRoomSession, saveRoomSession } from "../lib/session";
import { normalizeRoomCode, validateNickname, validateRoomCode } from "../lib/validation";

interface JoinPageProps {
  onNavigate: (path: string) => void;
}

export function JoinPage({ onNavigate }: JoinPageProps) {
  const initialCode = normalizeRoomCode(
    new URLSearchParams(window.location.search).get("code") ?? ""
  );
  const [codeInput, setCodeInput] = useState(initialCode);
  const [nicknameInput, setNicknameInput] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [retryAfterSec, setRetryAfterSec] = useState<number | null>(null);
  const [roomHint, setRoomHint] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const existingSession =
    validateRoomCode(codeInput) === null ? loadRoomSession(codeInput) : null;

  useEffect(() => {
    if (retryAfterSec === null || retryAfterSec <= 0) return;
    const id = window.setInterval(() => {
      setRetryAfterSec((s) => (s && s > 1 ? s - 1 : null));
    }, 1000);
    return () => window.clearInterval(id);
  }, [retryAfterSec]);

  useEffect(() => {
    const clean = normalizeRoomCode(codeInput);
    if (validateRoomCode(clean) !== null) {
      setRoomHint(null);
      return;
    }
    let active = true;
    getPublicRoom(clean)
      .then((info) => {
        if (!active) return;
        if (!info.exists) {
          setRoomHint("Room not found.");
        } else if (info.status !== "LOBBY") {
          setRoomHint(`Room is currently ${info.status} (joining closed).`);
        } else {
          setRoomHint(`Room open (${info.player_count} joined).`);
        }
      })
      .catch(() => {
        if (active) setRoomHint(null);
      });
    return () => {
      active = false;
    };
  }, [codeInput]);

  async function handleSubmit(e: FormEvent) {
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
    <main className="mx-auto max-w-md px-4 py-8">
      <button
        type="button"
        onClick={() => onNavigate("/")}
        className="mb-4 inline-flex items-center gap-2 text-sm font-bold hover:underline"
        style={{ color: "var(--text-secondary)" }}
      >
        <ArrowLeft className="h-4 w-4" aria-hidden="true" />
        <span>Back to home</span>
      </button>

      <section
        className="rounded-3xl border p-6 shadow-sm"
        style={{ backgroundColor: "var(--bg-surface)", borderColor: "var(--border-subtle)" }}
      >
        <h1 className="text-2xl font-black">Join a Quizzy Room</h1>

        {existingSession && existingSession.role === "player" ? (
          <div className="mt-4">
            <StatusBanner
              variant="info"
              title="Active session found"
              message={`Resume as ${existingSession.nickname ?? "player"} in ${existingSession.roomCode}.`}
              actionLabel="Resume"
              onAction={() => onNavigate(`/play/${existingSession.roomCode}`)}
            />
          </div>
        ) : null}

        <form onSubmit={handleSubmit} className="mt-5 space-y-4" noValidate>
          <div>
            <label htmlFor="join-room-code" className="block text-sm font-bold">
              Room Code
            </label>
            <input
              id="join-room-code"
              type="text"
              maxLength={6}
              autoCapitalize="characters"
              autoComplete="off"
              value={codeInput}
              onChange={(e) => setCodeInput(normalizeRoomCode(e.target.value))}
              className="mt-1 w-full rounded-xl border px-4 py-3 font-mono text-xl font-black tracking-widest uppercase"
              style={{ backgroundColor: "var(--bg-canvas)", borderColor: "var(--border-subtle)" }}
            />
            {roomHint ? (
              <p className="mt-1 text-xs font-semibold" style={{ color: "var(--text-secondary)" }}>
                {roomHint}
              </p>
            ) : null}
          </div>

          <div>
            <label htmlFor="join-nickname" className="block text-sm font-bold">
              Nickname
            </label>
            <input
              id="join-nickname"
              type="text"
              maxLength={20}
              value={nicknameInput}
              onChange={(e) => setNicknameInput(e.target.value)}
              placeholder="Enter nickname"
              className="mt-1 w-full rounded-xl border px-4 py-3 text-base font-semibold"
              style={{ backgroundColor: "var(--bg-canvas)", borderColor: "var(--border-subtle)" }}
            />
          </div>

          {errorMsg ? (
            <StatusBanner
              variant="error"
              title="Join failed"
              message={retryAfterSec ? `${errorMsg} Retry in ${retryAfterSec}s.` : errorMsg}
            />
          ) : null}

          <button
            type="submit"
            disabled={submitting || Boolean(retryAfterSec)}
            className="min-h-14 w-full rounded-2xl bg-teal-700 px-5 py-3 text-base font-extrabold text-white transition hover:bg-teal-800 disabled:opacity-60"
          >
            {submitting ? "Joining..." : "Join Game"}
          </button>
        </form>
      </section>
    </main>
  );
}

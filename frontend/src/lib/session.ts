import type { QuizCreatePayload } from "../types/protocol";

export interface RoomSession {
  roomCode: string;
  role: "host" | "player";
  token: string;
  playerId?: string;
  nickname?: string;
}

export type ThemeMode = "light" | "dark";

const SESSION_PREFIX = "quizzy:session:";
const HOST_DRAFT_KEY = "quizzy:host_draft";
const THEME_KEY = "quizzy:theme";

export function saveRoomSession(session: RoomSession): void {
  const code = session.roomCode.toUpperCase();
  window.sessionStorage.setItem(`${SESSION_PREFIX}${code}`, JSON.stringify(session));
}

export function loadRoomSession(roomCode: string): RoomSession | null {
  const raw = window.sessionStorage.getItem(`${SESSION_PREFIX}${roomCode.toUpperCase()}`);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as RoomSession;
    if (!parsed.token || !parsed.role) return null;
    return parsed;
  } catch {
    return null;
  }
}

export function clearRoomSession(roomCode: string): void {
  window.sessionStorage.removeItem(`${SESSION_PREFIX}${roomCode.toUpperCase()}`);
}

export function saveHostDraft(draft: QuizCreatePayload): void {
  window.sessionStorage.setItem(HOST_DRAFT_KEY, JSON.stringify(draft));
}

export function loadHostDraft(): QuizCreatePayload | null {
  const raw = window.sessionStorage.getItem(HOST_DRAFT_KEY);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as QuizCreatePayload;
    if (typeof parsed.title !== "string" || !Array.isArray(parsed.questions)) {
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

export function clearHostDraft(): void {
  window.sessionStorage.removeItem(HOST_DRAFT_KEY);
}

export function loadTheme(): ThemeMode {
  const stored = window.localStorage.getItem(THEME_KEY);
  if (stored === "light" || stored === "dark") {
    return stored;
  }
  if (
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-color-scheme: dark)").matches
  ) {
    return "dark";
  }
  return "light";
}

export function saveTheme(theme: ThemeMode): void {
  window.localStorage.setItem(THEME_KEY, theme);
}

import type { ClientMessage, ServerMessage } from "../types/protocol";

export type ConnectionPhase =
  | "connecting"
  | "connected"
  | "reconnecting"
  | "closed"
  | "failed";

export interface CloseDecision {
  code: number;
  errorCode: string | null;
  reason: string;
  shouldReconnect: boolean;
  clearToken: boolean;
}

export interface QuizWsCallbacks {
  onPhaseChange: (phase: ConnectionPhase, detail?: CloseDecision) => void;
  onMessage: (msg: ServerMessage) => void;
  onClearToken: () => void;
}

export interface WsOptions {
  baseDelayMs?: number;
  maxDelayMs?: number;
  maxReconnectAttempts?: number;
  randomFn?: () => number;
}

const DEFAULT_MAX_ATTEMPTS = 12;

export function buildRoomWsUrl(roomCode: string): string {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}/ws/rooms/${encodeURIComponent(
    roomCode.toUpperCase()
  )}`;
}

export function classifyWsClose(code: number, lastErrorCode: string | null): CloseDecision {
  if (code === 4004 || lastErrorCode === "ROOM_NOT_FOUND") {
    return {
      code,
      errorCode: lastErrorCode ?? "ROOM_NOT_FOUND",
      reason: "This quiz room does not exist or has expired.",
      shouldReconnect: false,
      clearToken: true,
    };
  }

  if (code === 4002 || lastErrorCode === "SESSION_REPLACED") {
    return {
      code,
      errorCode: lastErrorCode ?? "SESSION_REPLACED",
      reason: "Your session was opened in another tab or window.",
      shouldReconnect: false,
      clearToken: false,
    };
  }

  if (code === 4008) {
    return {
      code,
      errorCode: lastErrorCode ?? "RATE_LIMITED",
      reason: "Disconnected due to sending too many messages too quickly.",
      shouldReconnect: false,
      clearToken: false,
    };
  }

  if (code === 4001) {
    // Definite invalid/evicted token clears storage; AUTH_TIMEOUT preserves token
    const isDefiniteInvalidToken =
      lastErrorCode === "UNAUTHORIZED" ||
      lastErrorCode === "AUTH_REQUIRED" ||
      lastErrorCode === "MALFORMED_MESSAGE";

    return {
      code,
      errorCode: lastErrorCode ?? "AUTH_FAILED",
      reason:
        lastErrorCode === "AUTH_TIMEOUT"
          ? "Authentication timed out. Please retry."
          : "Your session token is no longer valid. Please rejoin the room.",
      shouldReconnect: lastErrorCode === "AUTH_TIMEOUT",
      clearToken: isDefiniteInvalidToken,
    };
  }

  if (code === 1008) {
    return {
      code,
      errorCode: lastErrorCode ?? "POLICY_REJECTED",
      reason: "Connection rejected by server policy or room/IP connection limit.",
      shouldReconnect: false,
      clearToken: false,
    };
  }

  if (code === 1013) {
    return {
      code,
      errorCode: lastErrorCode ?? "SERVICE_UNAVAILABLE",
      reason: "Quizzy backing store is temporarily unavailable. Retrying...",
      shouldReconnect: true,
      clearToken: false,
    };
  }

  // 1001 (server shutdown / slow drop), 1006 (network drop), 1000 (unexpected close): reconnect safely
  return {
    code,
    errorCode: lastErrorCode,
    reason: "Connection lost. Attempting to reconnect...",
    shouldReconnect: true,
    clearToken: false,
  };
}

export function computeBackoffMs(
  attempt: number,
  code: number,
  baseDelayMs: number,
  maxDelayMs: number,
  randomFn: () => number
): number {
  const effectiveBase = code === 1013 ? Math.max(baseDelayMs, 2000) : baseDelayMs;
  const exponential = Math.min(maxDelayMs, effectiveBase * Math.pow(2, attempt));
  const jitter = 0.5 + 0.5 * randomFn();
  return Math.round(exponential * jitter);
}

export class QuizWsClient {
  private readonly roomCode: string;
  private readonly token: string;
  private readonly callbacks: QuizWsCallbacks;
  private readonly baseDelayMs: number;
  private readonly maxDelayMs: number;
  private readonly maxReconnectAttempts: number;
  private readonly randomFn: () => number;

  private ws: WebSocket | null = null;
  private closedManually = false;
  private reconnectAttempts = 0;
  private reconnectTimer: number | null = null;
  private lastErrorCode: string | null = null;
  private activeQuestionIndex = -1;

  constructor(
    roomCode: string,
    token: string,
    callbacks: QuizWsCallbacks,
    options: WsOptions = {}
  ) {
    this.roomCode = roomCode.toUpperCase();
    this.token = token;
    this.callbacks = callbacks;
    this.baseDelayMs = options.baseDelayMs ?? 500;
    this.maxDelayMs = options.maxDelayMs ?? 30_000;
    this.maxReconnectAttempts = options.maxReconnectAttempts ?? DEFAULT_MAX_ATTEMPTS;
    this.randomFn = options.randomFn ?? Math.random;
  }

  connect(): void {
    this.closedManually = false;
    this.openSocket(false);
  }

  disconnect(): void {
    this.closedManually = true;
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.ws) {
      try {
        this.ws.close(1000, "Client closed");
      } catch {
        // Ignore already-closed socket
      }
      this.ws = null;
    }
    this.callbacks.onPhaseChange("closed");
  }

  send(msg: Exclude<ClientMessage, { type: "auth" }>): boolean {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      return false;
    }
    this.ws.send(JSON.stringify(msg));
    return true;
  }

  private openSocket(isReconnect: boolean): void {
    this.lastErrorCode = null;
    this.callbacks.onPhaseChange(isReconnect ? "reconnecting" : "connecting");

    const socket = new WebSocket(buildRoomWsUrl(this.roomCode));
    this.ws = socket;

    socket.onopen = () => {
      if (this.closedManually || this.ws !== socket) return;
      this.reconnectAttempts = 0;
      socket.send(JSON.stringify({ type: "auth", token: this.token } satisfies ClientMessage));
    };

    socket.onmessage = (event: MessageEvent) => {
      if (this.ws !== socket || typeof event.data !== "string") return;
      let parsed: ServerMessage;
      try {
        parsed = JSON.parse(event.data) as ServerMessage;
      } catch {
        return;
      }

      if (parsed.type === "auth_ok") {
        this.callbacks.onPhaseChange("connected");
        this.callbacks.onMessage(parsed);
        return;
      }

      if (parsed.type === "error") {
        this.lastErrorCode = parsed.error.code;
        this.callbacks.onMessage(parsed);
        return;
      }

      if (parsed.type === "state_sync") {
        // Authoritative sync on connect/reconnect: reset activeQuestionIndex from server state
        this.activeQuestionIndex = parsed.current_question_index;
        this.callbacks.onMessage(parsed);
        return;
      }

      if (parsed.type === "question") {
        if (parsed.question_index < this.activeQuestionIndex) {
          return;
        }
        this.activeQuestionIndex = parsed.question_index;
        this.callbacks.onMessage(parsed);
        return;
      }

      if (
        parsed.type === "answer_progress" ||
        parsed.type === "question_closed"
      ) {
        if (parsed.question_index < this.activeQuestionIndex) {
          return;
        }
        this.callbacks.onMessage(parsed);
        return;
      }

      this.callbacks.onMessage(parsed);
    };

    socket.onerror = () => {
      // onclose handles reconnect classification without clearing tokens
    };

    socket.onclose = (event: CloseEvent) => {
      if (this.ws !== socket) return;
      this.ws = null;

      if (this.closedManually) {
        this.callbacks.onPhaseChange("closed");
        return;
      }

      const decision = classifyWsClose(event.code, this.lastErrorCode);
      if (decision.clearToken) {
        this.callbacks.onClearToken();
      }

      if (!decision.shouldReconnect) {
        this.callbacks.onPhaseChange("closed", decision);
        return;
      }

      if (this.reconnectAttempts >= this.maxReconnectAttempts) {
        this.callbacks.onPhaseChange("failed", {
          ...decision,
          shouldReconnect: false,
          reason: "Unable to reconnect after several attempts. Please retry manually.",
        });
        return;
      }

      const delayMs = computeBackoffMs(
        this.reconnectAttempts,
        event.code,
        this.baseDelayMs,
        this.maxDelayMs,
        this.randomFn
      );
      this.reconnectAttempts += 1;
      this.callbacks.onPhaseChange("reconnecting", decision);
      this.reconnectTimer = window.setTimeout(() => {
        this.reconnectTimer = null;
        if (!this.closedManually) {
          this.openSocket(true);
        }
      }, delayMs);
    };
  }
}

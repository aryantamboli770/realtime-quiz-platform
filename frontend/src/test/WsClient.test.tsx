import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { loadRoomSession, saveRoomSession } from "../lib/session";
import { QuizWsClient } from "../lib/wsClient";
import { PlayerRoomPage } from "../pages/PlayerRoomPage";
import { installMockWebSocket, MockWebSocket } from "./mockWebSocket";

describe("QuizWsClient close codes, token retention, backoff, and stale-question guard", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("sends auth first, ignores stale question index, and resets index on state_sync", () => {
    const restoreWs = installMockWebSocket();
    const received: string[] = [];

    try {
      const client = new QuizWsClient(
        "ABC234",
        "tok-123",
        {
          onPhaseChange: vi.fn(),
          onMessage: (m) => received.push(`${m.type}:${"question_index" in m ? m.question_index : ""}`),
          onClearToken: vi.fn(),
        },
        { baseDelayMs: 100 }
      );
      client.connect();
      const ws = MockWebSocket.instances[0];
      ws.simulateOpen();
      expect(JSON.parse(ws.sent[0])).toEqual({ type: "auth", token: "tok-123" });

      ws.simulateMessage({
        type: "question",
        question_index: 2,
        total_questions: 5,
        text: "Q3",
        options: ["A", "B"],
        time_limit_sec: 10,
        remaining_ms: 9000,
      });
      // Stale older question is dropped
      ws.simulateMessage({
        type: "question",
        question_index: 1,
        total_questions: 5,
        text: "Old Q2",
        options: ["A", "B"],
        time_limit_sec: 10,
        remaining_ms: 5000,
      });
      expect(received).toEqual(["question:2"]);

      // Authoritative state_sync resets activeQuestionIndex
      ws.simulateMessage({
        type: "state_sync",
        room_code: "ABC234",
        status: "QUESTION_OPEN",
        host_connected: true,
        players: [],
        current_question_index: 1,
        total_questions: 5,
        current_question: null,
        correct_index: null,
        has_answered: false,
        answered_count: 0,
        leaderboard: [],
      });
      ws.simulateMessage({
        type: "question",
        question_index: 1,
        total_questions: 5,
        text: "Synced Q2",
        options: ["A", "B"],
        time_limit_sec: 10,
        remaining_ms: 8000,
      });
      expect(received).toContain("question:1");
      client.disconnect();
    } finally {
      restoreWs();
    }
  });

  it("handles 1001/1006/1013 reconnect with jitter backoff and preserves token on AUTH_TIMEOUT", () => {
    vi.useFakeTimers();
    const restoreWs = installMockWebSocket();
    const onClearToken = vi.fn();
    const phases: string[] = [];

    try {
      const client = new QuizWsClient(
        "ABC234",
        "tok-keep",
        {
          onPhaseChange: (p) => phases.push(p),
          onMessage: vi.fn(),
          onClearToken,
        },
        { baseDelayMs: 500, maxDelayMs: 4000, randomFn: () => 0.5 }
      );
      client.connect();

      // 1006 abnormal drop -> schedules backoff reconnect (500 * 0.75 = 375ms), keeps token
      MockWebSocket.instances[0].simulateClose(1006);
      expect(onClearToken).not.toHaveBeenCalled();
      expect(phases[phases.length - 1]).toBe("reconnecting");
      vi.advanceTimersByTime(375);
      expect(MockWebSocket.instances).toHaveLength(2);

      // 1013 service unavailable -> reconnects with slower backoff, keeps token
      MockWebSocket.instances[1].simulateClose(1013);
      expect(onClearToken).not.toHaveBeenCalled();
      vi.advanceTimersByTime(3000);
      expect(MockWebSocket.instances).toHaveLength(3);

      // 4001 with AUTH_TIMEOUT -> keeps token!
      MockWebSocket.instances[2].simulateOpen();
      MockWebSocket.instances[2].simulateMessage({
        type: "error",
        error: { code: "AUTH_TIMEOUT", message: "Authentication timed out." },
      });
      MockWebSocket.instances[2].simulateClose(4001);
      expect(onClearToken).not.toHaveBeenCalled();

      // Network error (onerror + 1006) -> keeps token and schedules reconnect
      vi.advanceTimersByTime(1000);
      expect(MockWebSocket.instances).toHaveLength(4);
      MockWebSocket.instances[3].simulateError();
      MockWebSocket.instances[3].simulateClose(1006);
      expect(onClearToken).not.toHaveBeenCalled();
      expect(phases[phases.length - 1]).toBe("reconnecting");

      // Bare 4001 without definite invalid-token error code -> keeps token
      vi.advanceTimersByTime(1000);
      expect(MockWebSocket.instances).toHaveLength(5);
      MockWebSocket.instances[4].simulateClose(4001);
      expect(onClearToken).not.toHaveBeenCalled();

      client.disconnect();
    } finally {
      restoreWs();
    }
  });

  it.each([
    {
      code: 4002,
      errorCode: "SESSION_REPLACED",
      expectedText: /opened in another tab/i,
      shouldClear: false,
    },
    {
      code: 4008,
      errorCode: "RATE_LIMITED",
      expectedText: /too many messages/i,
      shouldClear: false,
    },
    {
      code: 1008,
      errorCode: null,
      expectedText: /server policy or room\/IP connection limit/i,
      shouldClear: false,
    },
    {
      code: 4004,
      errorCode: "ROOM_NOT_FOUND",
      expectedText: /does not exist or has expired/i,
      shouldClear: true,
    },
    {
      code: 4001,
      errorCode: "UNAUTHORIZED",
      expectedText: /Your session token is no longer valid/i,
      shouldClear: true,
    },
  ])(
    "renders clear banner for close code $code ($errorCode) without auto-reconnecting",
    ({ code, errorCode, expectedText, shouldClear }) => {
      const restoreWs = installMockWebSocket();
      saveRoomSession({
        roomCode: "ABC234",
        role: "player",
        token: "player-tok",
        playerId: "p1",
        nickname: "Alice",
      });

      try {
        render(<PlayerRoomPage roomCode="ABC234" onNavigate={vi.fn()} />);
        const ws = MockWebSocket.instances[0];
        act(() => {
          ws.simulateOpen();
          if (errorCode) {
            ws.simulateMessage({
              type: "error",
              error: { code: errorCode, message: "Server error message" },
            });
          }
          ws.simulateClose(code);
        });

        expect(screen.getByText(expectedText)).toBeInTheDocument();
        expect(MockWebSocket.instances).toHaveLength(1);
        expect(loadRoomSession("ABC234") === null).toBe(shouldClear);
      } finally {
        restoreWs();
      }
    }
  );
});

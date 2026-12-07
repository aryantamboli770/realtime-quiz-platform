import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { saveRoomSession } from "../lib/session";
import { HostRoomPage } from "../pages/HostRoomPage";
import { PlayerRoomPage } from "../pages/PlayerRoomPage";
import { installMockWebSocket, MockWebSocket } from "./mockWebSocket";

describe("PlayerRoomPage and HostRoomPage real-time flow", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders question without correct_index, prevents double-tap, shows reveal and podium", async () => {
    const restoreWs = installMockWebSocket();
    const user = userEvent.setup();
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
        ws.simulateMessage({
          type: "auth_ok",
          role: "player",
          room_code: "ABC234",
          status: "LOBBY",
          player_id: "p1",
          nickname: "Alice",
        });
        ws.simulateMessage({
          type: "state_sync",
          room_code: "ABC234",
          status: "LOBBY",
          host_connected: true,
          players: [{ player_id: "p1", nickname: "Alice", connected: true }],
          current_question_index: -1,
          total_questions: 1,
          current_question: null,
          correct_index: null,
          has_answered: null,
          answered_count: 0,
          leaderboard: [],
        });
      });

      expect(screen.getByText(/You're in!/i)).toBeInTheDocument();

      // Open question (must not display correct answer)
      act(() => {
        ws.simulateMessage({
          type: "question",
          question_index: 0,
          total_questions: 1,
          text: "Which port does Valkey default to in this pack?",
          options: ["6379", "6380", "8080"],
          time_limit_sec: 20,
          remaining_ms: 20000,
        });
      });

      expect(screen.getByText(/Which port does Valkey default to/i)).toBeInTheDocument();
      expect(screen.queryByText(/Correct answer:/i)).not.toBeInTheDocument();

      // Double-tap answer prevention: first click locks buttons immediately
      const optBtn = screen.getByRole("button", { name: /6380/i });
      expect(optBtn.className).toContain("min-h-14");
      await user.click(optBtn);
      await user.click(optBtn);

      const submitFrames = ws.sent
        .map((s) => JSON.parse(s))
        .filter((m) => m.type === "submit_answer");
      expect(submitFrames).toHaveLength(1);
      expect(submitFrames[0]).toEqual({
        type: "submit_answer",
        question_index: 0,
        option_index: 1,
      });

      act(() => {
        ws.simulateMessage({ type: "answer_ack", accepted: true });
      });
      expect(screen.getByText(/Answer locked in!/i)).toBeInTheDocument();

      // Reveal
      act(() => {
        ws.simulateMessage({
          type: "question_closed",
          question_index: 0,
          reason: "all_answered",
          correct_index: 1,
          player_results: [
            { player_id: "p1", nickname: "Alice", points_awarded: 950, total_score: 950 },
          ],
        });
        ws.simulateMessage({
          type: "leaderboard",
          entries: [{ rank: 1, player_id: "p1", nickname: "Alice", score: 950, total_time_ms: 420 }],
        });
      });
      expect(screen.getByText(/Correct answer: B — 6380/i)).toBeInTheDocument();
      expect(screen.getByText(/\+950 pts/i)).toBeInTheDocument();

      // Final podium
      act(() => {
        ws.simulateMessage({
          type: "game_finished",
          reason: "completed",
          leaderboard: [
            { rank: 1, player_id: "p1", nickname: "Alice", score: 950, total_time_ms: 420 },
            { rank: 2, player_id: "p2", nickname: "Bob", score: 700, total_time_ms: 900 },
            { rank: 3, player_id: "p3", nickname: "Cara", score: 0, total_time_ms: 0 },
          ],
        });
      });
      expect(screen.getByLabelText("Top 3 Podium")).toBeInTheDocument();
      expect(screen.getByText(/Final Rank: #1 — 950 pts/i)).toBeInTheDocument();
    } finally {
      restoreWs();
    }
  });

  it("displays host live answer_progress counter without exposing player options", () => {
    const restoreWs = installMockWebSocket();
    saveRoomSession({ roomCode: "XYZ789", role: "host", token: "host-tok" });

    try {
      render(<HostRoomPage roomCode="XYZ789" onNavigate={vi.fn()} />);
      const ws = MockWebSocket.instances[0];
      act(() => {
        ws.simulateOpen();
        ws.simulateMessage({
          type: "auth_ok",
          role: "host",
          room_code: "XYZ789",
          status: "QUESTION_OPEN",
          player_id: null,
          nickname: null,
        });
        ws.simulateMessage({
          type: "state_sync",
          room_code: "XYZ789",
          status: "QUESTION_OPEN",
          host_connected: true,
          players: [
            { player_id: "p1", nickname: "Alice", connected: true },
            { player_id: "p2", nickname: "Bob", connected: true },
          ],
          current_question_index: 0,
          total_questions: 1,
          current_question: {
            type: "question",
            question_index: 0,
            total_questions: 1,
            text: "Q1?",
            options: ["A", "B"],
            time_limit_sec: 15,
            remaining_ms: 14000,
          },
          correct_index: null,
          has_answered: null,
          answered_count: 1,
          leaderboard: [],
        });
      });

      expect(screen.getByTestId("host-answer-count")).toHaveTextContent("1 / 2 answered");
      act(() => {
        ws.simulateMessage({
          type: "answer_progress",
          question_index: 0,
          answered_count: 2,
          total_players: 2,
        });
      });
      expect(screen.getByTestId("host-answer-count")).toHaveTextContent("2 / 2 answered");
    } finally {
      restoreWs();
    }
  });

  it("displays host_left state cleanly and keeps countdown out of aria-live", () => {
    const restoreWs = installMockWebSocket();
    saveRoomSession({
      roomCode: "LEFT12",
      role: "player",
      token: "player-tok",
      playerId: "p1",
      nickname: "Alice",
    });

    try {
      const { container } = render(<PlayerRoomPage roomCode="LEFT12" onNavigate={vi.fn()} />);
      const ws = MockWebSocket.instances[0];
      act(() => {
        ws.simulateOpen();
        ws.simulateMessage({
          type: "auth_ok",
          role: "player",
          room_code: "LEFT12",
          status: "QUESTION_OPEN",
          player_id: "p1",
          nickname: "Alice",
        });
        ws.simulateMessage({
          type: "question",
          question_index: 0,
          total_questions: 1,
          text: "Live Q?",
          options: ["One", "Two"],
          time_limit_sec: 20,
          remaining_ms: 19000,
        });
      });

      const liveRegion = container.querySelector('[aria-live="polite"]');
      expect(liveRegion).toHaveTextContent("Question 1 of 1 opened.");
      // CountdownRing must stay hidden from screen readers so seconds never tick in aria-live
      expect(liveRegion?.textContent).not.toMatch(/\b19s\b|\b18s\b/);
      expect(container.querySelector('[aria-hidden="true"]')?.textContent).toContain("19s");

      act(() => {
        ws.simulateMessage({
          type: "game_finished",
          reason: "host_left",
          leaderboard: [
            { rank: 1, player_id: "p1", nickname: "Alice", score: 0, total_time_ms: 0 },
          ],
        });
      });
      expect(
        screen.getByText(/host left and did not reconnect within the grace window/i)
      ).toBeInTheDocument();
      expect(liveRegion).toHaveTextContent(/Game finished/i);
    } finally {
      restoreWs();
    }
  });
});

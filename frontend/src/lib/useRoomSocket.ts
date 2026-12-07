import { useCallback, useEffect, useRef, useState } from "react";
import { clearRoomSession } from "./session";
import {
  QuizWsClient,
  type CloseDecision,
  type ConnectionPhase,
} from "./wsClient";
import type {
  ClientMessage,
  LeaderboardEntry,
  LobbyPlayer,
  QuestionClosedMessage,
  QuestionMessage,
  RoomState,
  ServerMessage,
} from "../types/protocol";

export interface RoomUiState {
  phase: ConnectionPhase;
  closeDecision: CloseDecision | null;
  status: RoomState;
  hostConnected: boolean;
  players: LobbyPlayer[];
  currentQuestionIndex: number;
  totalQuestions: number;
  currentQuestion: QuestionMessage | null;
  questionKey: string;
  answeredCount: number;
  totalPlayers: number;
  hasAnswered: boolean;
  submittingAnswer: boolean;
  closedInfo: QuestionClosedMessage | null;
  revealedCorrectIndex: number | null;
  leaderboard: LeaderboardEntry[];
  finishedReason: "completed" | "host_ended" | "host_left" | null;
  lastError: { code: string; message: string } | null;
  liveAnnouncement: string;
  tokenCleared: boolean;
}

export function useRoomSocket(roomCode: string, token: string | null) {
  const clientRef = useRef<QuizWsClient | null>(null);
  const [connectNonce, setConnectNonce] = useState(0);
  const [state, setState] = useState<RoomUiState>({
    phase: token ? "connecting" : "closed",
    closeDecision: null,
    status: "LOBBY",
    hostConnected: true,
    players: [],
    currentQuestionIndex: -1,
    totalQuestions: 0,
    currentQuestion: null,
    questionKey: "none",
    answeredCount: 0,
    totalPlayers: 0,
    hasAnswered: false,
    submittingAnswer: false,
    closedInfo: null,
    revealedCorrectIndex: null,
    leaderboard: [],
    finishedReason: null,
    lastError: null,
    liveAnnouncement: "",
    tokenCleared: false,
  });

  const handleMessage = useCallback((msg: ServerMessage) => {
    setState((prev) => {
      switch (msg.type) {
        case "auth_ok":
          return {
            ...prev,
            status: msg.status,
            lastError: null,
            closeDecision: null,
          };

        case "lobby_update":
          return {
            ...prev,
            hostConnected: msg.host_connected,
            players: msg.players,
            totalPlayers: msg.player_count,
          };

        case "presence_update":
          return {
            ...prev,
            hostConnected: msg.host_connected,
            players: msg.players,
            totalPlayers: msg.players.length,
          };

        case "state_sync": {
          const syncAnnouncement =
            msg.status === "QUESTION_OPEN" && msg.current_question
              ? `Question ${msg.current_question.question_index + 1} of ${msg.total_questions} open.`
              : msg.status === "QUESTION_CLOSED"
              ? "Question closed — answer revealed."
              : msg.status === "FINISHED"
              ? "Game finished."
              : prev.liveAnnouncement;

          return {
            ...prev,
            status: msg.status,
            hostConnected: msg.host_connected,
            players: msg.players,
            totalPlayers: msg.players.length,
            currentQuestionIndex: msg.current_question_index,
            totalQuestions: msg.total_questions,
            currentQuestion: msg.current_question,
            questionKey: msg.current_question
              ? `${msg.current_question.question_index}:${msg.current_question.remaining_ms}:${Date.now()}`
              : `sync:${msg.current_question_index}`,
            hasAnswered: Boolean(msg.has_answered),
            submittingAnswer: false,
            answeredCount: msg.answered_count,
            revealedCorrectIndex: msg.correct_index,
            closedInfo: null,
            leaderboard: msg.leaderboard,
            liveAnnouncement: syncAnnouncement,
          };
        }

        case "question":
          return {
            ...prev,
            status: "QUESTION_OPEN",
            currentQuestionIndex: msg.question_index,
            totalQuestions: msg.total_questions,
            currentQuestion: msg,
            questionKey: `${msg.question_index}:${msg.remaining_ms}:${Date.now()}`,
            answeredCount: 0,
            hasAnswered: false,
            submittingAnswer: false,
            closedInfo: null,
            revealedCorrectIndex: null,
            lastError: null,
            liveAnnouncement: `Question ${msg.question_index + 1} of ${msg.total_questions} opened.`,
          };

        case "answer_ack":
          return {
            ...prev,
            hasAnswered: true,
            submittingAnswer: false,
          };

        case "answer_progress":
          return {
            ...prev,
            answeredCount: msg.answered_count,
            totalPlayers: msg.total_players,
          };

        case "question_closed":
          return {
            ...prev,
            status: "QUESTION_CLOSED",
            submittingAnswer: false,
            closedInfo: msg,
            revealedCorrectIndex: msg.correct_index,
            liveAnnouncement: `Question ${msg.question_index + 1} closed. Correct answer revealed.`,
          };

        case "leaderboard":
          return {
            ...prev,
            leaderboard: msg.entries,
          };

        case "game_finished":
          return {
            ...prev,
            status: "FINISHED",
            submittingAnswer: false,
            finishedReason: msg.reason,
            leaderboard: msg.leaderboard,
            liveAnnouncement: "Game finished. Final leaderboard ready.",
          };

        case "error":
          return {
            ...prev,
            submittingAnswer: false,
            lastError: msg.error,
          };

        default:
          return prev;
      }
    });
  }, []);

  useEffect(() => {
    if (!token) {
      return;
    }

    const client = new QuizWsClient(roomCode, token, {
      onPhaseChange: (phase, detail) => {
        setState((prev) => ({
          ...prev,
          phase,
          closeDecision: detail ?? (phase === "connected" ? null : prev.closeDecision),
        }));
      },
      onMessage: handleMessage,
      onClearToken: () => {
        clearRoomSession(roomCode);
        setState((prev) => ({ ...prev, tokenCleared: true }));
      },
    });
    clientRef.current = client;
    client.connect();

    return () => {
      client.disconnect();
      if (clientRef.current === client) {
        clientRef.current = null;
      }
    };
  }, [roomCode, token, connectNonce, handleMessage]);

  const sendAction = useCallback((msg: Exclude<ClientMessage, { type: "auth" }>) => {
    if (msg.type === "submit_answer") {
      setState((prev) => {
        if (prev.hasAnswered || prev.submittingAnswer) return prev;
        return { ...prev, submittingAnswer: true, lastError: null };
      });
    } else {
      setState((prev) => ({ ...prev, lastError: null }));
    }
    return clientRef.current?.send(msg) ?? false;
  }, []);

  const announce = useCallback((message: string) => {
    setState((prev) => ({ ...prev, liveAnnouncement: message }));
  }, []);

  const reconnectNow = useCallback(() => {
    setConnectNonce((n) => n + 1);
  }, []);

  return { state, sendAction, announce, reconnectNow };
}

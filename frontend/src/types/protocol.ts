export type RoomState = "LOBBY" | "QUESTION_OPEN" | "QUESTION_CLOSED" | "FINISHED";

export interface QuizQuestionPayload {
  text: string;
  options: string[];
  correct_index: number;
  time_limit_sec: number;
}

export interface QuizCreatePayload {
  title: string;
  questions: QuizQuestionPayload[];
}

export interface CreateRoomResponse {
  code: string;
  host_token: string;
  status: RoomState;
  question_count: number;
}

export interface JoinRoomResponse {
  code: string;
  player_id: string;
  nickname: string;
  player_token: string;
  status: RoomState;
}

export interface PublicRoomResponse {
  exists: boolean;
  code: string;
  status: RoomState | null;
  player_count: number;
}

export interface LobbyPlayer {
  player_id: string;
  nickname: string;
  connected: boolean;
}

export interface QuestionMessage {
  type: "question";
  question_index: number;
  total_questions: number;
  text: string;
  options: string[];
  time_limit_sec: number;
  remaining_ms: number;
}

export interface PlayerQuestionResult {
  player_id: string;
  nickname: string;
  points_awarded: number;
  total_score: int_number;
}

type int_number = number;

export interface LeaderboardEntry {
  rank: number;
  player_id: string;
  nickname: string;
  score: number;
  total_time_ms: number;
}

export interface AuthOkMessage {
  type: "auth_ok";
  role: "host" | "player";
  room_code: string;
  status: RoomState;
  player_id: string | null;
  nickname: string | null;
}

export interface LobbyUpdateMessage {
  type: "lobby_update";
  player_count: number;
  host_connected: boolean;
  players: LobbyPlayer[];
}

export interface PresenceUpdateMessage {
  type: "presence_update";
  host_connected: boolean;
  players: LobbyPlayer[];
}

export interface AnswerAckMessage {
  type: "answer_ack";
  accepted: true;
}

export interface AnswerProgressMessage {
  type: "answer_progress";
  question_index: number;
  answered_count: number;
  total_players: number;
}

export interface QuestionClosedMessage {
  type: "question_closed";
  question_index: number;
  reason: "timeout" | "all_answered" | "host_closed";
  correct_index: number;
  player_results: PlayerQuestionResult[];
}

export interface LeaderboardMessage {
  type: "leaderboard";
  entries: LeaderboardEntry[];
}

export interface StateSyncMessage {
  type: "state_sync";
  room_code: string;
  status: RoomState;
  host_connected: boolean;
  players: LobbyPlayer[];
  current_question_index: number;
  total_questions: number;
  current_question: QuestionMessage | NoneOrNull<QuestionMessage>;
  correct_index: number | null;
  has_answered: boolean | null;
  answered_count: number;
  leaderboard: LeaderboardEntry[];
}

type NoneOrNull<T> = T | null;

export interface GameFinishedMessage {
  type: "game_finished";
  reason: "completed" | "host_ended" | "host_left";
  leaderboard: LeaderboardEntry[];
}

export interface ErrorMessage {
  type: "error";
  error: {
    code: string;
    message: string;
  };
}

export type ServerMessage =
  | AuthOkMessage
  | LobbyUpdateMessage
  | PresenceUpdateMessage
  | QuestionMessage
  | AnswerAckMessage
  | AnswerProgressMessage
  | QuestionClosedMessage
  | LeaderboardMessage
  | StateSyncMessage
  | GameFinishedMessage
  | ErrorMessage;

export type ClientMessage =
  | { type: "auth"; token: string }
  | { type: "start_game" }
  | { type: "next_question" }
  | { type: "close_question" }
  | { type: "end_game" }
  | { type: "submit_answer"; question_index: number; option_index: number };

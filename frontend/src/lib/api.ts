import type {
  CreateRoomResponse,
  JoinRoomResponse,
  PublicRoomResponse,
  QuizCreatePayload,
} from "../types/protocol";

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly retryAfterSec: number | null;

  constructor(
    code: string,
    message: string,
    status: number,
    retryAfterSec: number | null = null
  ) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
    this.retryAfterSec = retryAfterSec;
  }
}

async function requestJson<T>(input: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(input, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    throw new ApiError(
      "NETWORK_ERROR",
      "Could not reach the Quizzy server. Check your connection and try again.",
      0
    );
  }

  const retryHeader = response.headers.get("Retry-After");
  const retryAfterSec = retryHeader ? Math.max(1, Number.parseInt(retryHeader, 10) || 1) : null;

  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }

  if (!response.ok) {
    const errObj =
      body &&
      typeof body === "object" &&
      "error" in body &&
      body.error &&
      typeof body.error === "object"
        ? (body.error as { code?: string; message?: string })
        : null;
    throw new ApiError(
      errObj?.code ?? "HTTP_ERROR",
      errObj?.message ?? `Request failed (${response.status}).`,
      response.status,
      retryAfterSec
    );
  }

  return body as T;
}

export async function createRoom(payload: QuizCreatePayload): Promise<CreateRoomResponse> {
  return requestJson<CreateRoomResponse>("/api/rooms", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function joinRoom(code: string, nickname: string): Promise<JoinRoomResponse> {
  return requestJson<JoinRoomResponse>(`/api/rooms/${encodeURIComponent(code)}/join`, {
    method: "POST",
    body: JSON.stringify({ nickname }),
  });
}

export async function getPublicRoom(code: string): Promise<PublicRoomResponse> {
  return requestJson<PublicRoomResponse>(`/api/rooms/${encodeURIComponent(code)}`);
}

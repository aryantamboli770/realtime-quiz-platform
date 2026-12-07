import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { loadRoomSession } from "../lib/session";

describe("Landing, Join validation, API error states, and 404", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("validates wrong code format, invalid nickname, and uppercases room code", async () => {
    const user = userEvent.setup();
    render(<App />);

    const codeInput = screen.getByLabelText(/6-Character Room Code/i);
    await user.type(codeInput, "ab01ol");
    expect(codeInput).toHaveValue("AB01OL");

    await user.type(screen.getByLabelText(/Nickname/i), "Alice");
    await user.click(screen.getByRole("button", { name: /Join Room/i }));

    expect(screen.getByText(/never used in room codes/i)).toBeInTheDocument();

    // Test invalid nickname (invisible zero-width char)
    await user.clear(codeInput);
    await user.type(codeInput, "ABC234");
    const nickInput = screen.getByLabelText(/Nickname/i);
    await user.clear(nickInput);
    await user.type(nickInput, "A\u200bB");
    await user.click(screen.getByRole("button", { name: /Join Room/i }));
    expect(screen.getByText(/disallowed control or invisible/i)).toBeInTheDocument();
  });

  it("shows server errors (nickname taken, rate limited with Retry-After) and joins cleanly", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.spyOn(globalThis, "fetch");

    // 1. Nickname taken (409)
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          error: { code: "NICKNAME_TAKEN", message: "That nickname is already taken in this room." },
        }),
        { status: 409, headers: { "Content-Type": "application/json" } }
      )
    );

    render(<App />);
    await user.type(screen.getByLabelText(/6-Character Room Code/i), "abc234");
    await user.type(screen.getByLabelText(/Nickname/i), "Alice");
    await user.click(screen.getByRole("button", { name: /Join Room/i }));
    expect(await screen.findByText(/already taken in this room/i)).toBeInTheDocument();

    // 2. Room not found (404)
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          error: { code: "ROOM_NOT_FOUND", message: "Room not found." },
        }),
        { status: 404, headers: { "Content-Type": "application/json" } }
      )
    );
    await user.click(screen.getByRole("button", { name: /Join Room/i }));
    expect(await screen.findByText(/Room not found\./i)).toBeInTheDocument();

    // 3. Room full (409)
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          error: { code: "ROOM_FULL", message: "This room is full." },
        }),
        { status: 409, headers: { "Content-Type": "application/json" } }
      )
    );
    await user.click(screen.getByRole("button", { name: /Join Room/i }));
    expect(await screen.findByText(/This room is full\./i)).toBeInTheDocument();

    // 4. Game already started (409)
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          error: { code: "GAME_ALREADY_STARTED", message: "This quiz has already started." },
        }),
        { status: 409, headers: { "Content-Type": "application/json" } }
      )
    );
    await user.click(screen.getByRole("button", { name: /Join Room/i }));
    expect(await screen.findByText(/already started/i)).toBeInTheDocument();

    // 5. Rate limited (429 + Retry-After)
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          error: { code: "RATE_LIMITED", message: "Too many requests from this client." },
        }),
        {
          status: 429,
          headers: { "Content-Type": "application/json", "Retry-After": "12" },
        }
      )
    );
    await user.click(screen.getByRole("button", { name: /Join Room/i }));
    expect(await screen.findByText(/Try again in 12s/i)).toBeInTheDocument();
  });

  it("stores player token in sessionStorage on join and handles 404 route", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          code: "ABC234",
          player_id: "p1",
          nickname: "Alice",
          player_token: "secret-player-token",
          status: "LOBBY",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )
    );

    // Prevent real WS connect in this join-only test
    const originalWs = globalThis.WebSocket;
    // @ts-expect-error minimal stub
    globalThis.WebSocket = class {
      close() {}
      send() {}
    };

    try {
      render(<App />);
      await user.type(screen.getByLabelText(/6-Character Room Code/i), "ABC234");
      await user.type(screen.getByLabelText(/Nickname/i), "Alice");
      await user.click(screen.getByRole("button", { name: /Join Room/i }));

      expect(await screen.findByText(/Playing as Alice/i)).toBeInTheDocument();
      const saved = loadRoomSession("ABC234");
      expect(saved?.token).toBe("secret-player-token");
      expect(window.location.href).not.toContain("secret-player-token");
    } finally {
      globalThis.WebSocket = originalWs;
    }

    // 404 route
    window.history.pushState({}, "", "/does-not-exist");
    render(<App />);
    expect(screen.getByText("404")).toBeInTheDocument();
    expect(screen.getByText(/Page not found/i)).toBeInTheDocument();
  });
});

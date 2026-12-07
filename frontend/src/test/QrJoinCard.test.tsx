import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { QrJoinCard } from "../components/QrJoinCard";

describe("QrJoinCard copy join link", () => {
  const originalClipboard = navigator.clipboard;
  const originalExecCommand = document.execCommand;

  afterEach(() => {
    Object.defineProperty(navigator, "clipboard", {
      value: originalClipboard,
      configurable: true,
    });
    document.execCommand = originalExecCommand;
    vi.restoreAllMocks();
  });

  it("uses navigator.clipboard.writeText when available", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    render(<QrJoinCard roomCode="5H7YHF" />);
    await user.click(screen.getByRole("button", { name: /Copy join link/i }));

    expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/join?code=5H7YHF`);
    expect(screen.getByText(/Copied join link/i)).toBeInTheDocument();
  });

  it("falls back to execCommand when navigator.clipboard is unavailable on HTTP LAN origins", async () => {
    const user = userEvent.setup();
    Object.defineProperty(navigator, "clipboard", {
      value: undefined,
      configurable: true,
    });
    const execMock = vi.fn().mockReturnValue(true);
    document.execCommand = execMock;

    render(<QrJoinCard roomCode="5H7YHF" />);
    await user.click(screen.getByRole("button", { name: /Copy join link/i }));

    expect(execMock).toHaveBeenCalledWith("copy");
    expect(screen.getByText(/Copied join link/i)).toBeInTheDocument();
  });

  it("shows a fallback alert if both clipboard API and execCommand fail", async () => {
    const user = userEvent.setup();
    Object.defineProperty(navigator, "clipboard", {
      value: undefined,
      configurable: true,
    });
    document.execCommand = vi.fn().mockReturnValue(false);

    render(<QrJoinCard roomCode="5H7YHF" />);
    await user.click(screen.getByRole("button", { name: /Copy join link/i }));

    expect(screen.getByRole("alert")).toHaveTextContent(/select and copy the link above/i);
  });
});

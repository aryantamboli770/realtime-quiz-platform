import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Header } from "../components/Header";

describe("Header Scoring rules dialog", () => {
  it("opens scoring rules dialog from header button and closes on button or Escape", async () => {
    const user = userEvent.setup();
    render(<Header theme="light" onToggleTheme={vi.fn()} onNavigateHome={vi.fn()} />);

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Scoring/i }));
    const dialog = screen.getByRole("dialog");
    expect(dialog).toBeInTheDocument();
    expect(dialog).toHaveTextContent(/500–1,000 pts/i);
    expect(dialog).toHaveTextContent(/correct answers only/i);

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Scoring/i }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Got it/i }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

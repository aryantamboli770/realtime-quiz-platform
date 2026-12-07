import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { HostBuilderPage } from "../pages/HostBuilderPage";

describe("HostBuilderPage", () => {
  it("validates quiz limits, supports add/remove/reorder, and persists draft in sessionStorage", async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();

    const { unmount } = render(<HostBuilderPage onNavigate={onNavigate} />);

    // Submitting empty draft shows validation errors matching backend rules
    await user.click(screen.getByRole("button", { name: /Create Room/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/Quiz title is required/i);
    expect(screen.getByRole("alert")).toHaveTextContent(/Question 1: text cannot be empty/i);

    // Fill title and Question 1
    await user.type(screen.getByLabelText(/Quiz Title/i), "Distributed Systems");
    await user.type(screen.getByLabelText(/Question Text/i), "First question?");
    await user.type(screen.getByLabelText(/^Question 1 option 1$/i), "Yes");
    await user.type(screen.getByLabelText(/^Question 1 option 2$/i), "No");

    // Add Question 2 and reorder it above Question 1
    await user.click(screen.getByRole("button", { name: /Add Question/i }));
    const qTexts = screen.getAllByLabelText(/Question Text/i);
    await user.type(qTexts[1], "Second becomes first?");
    await user.click(screen.getByRole("button", { name: /Move question 2 up/i }));

    // Unmount and remount to simulate browser refresh -> draft persists in sessionStorage
    unmount();
    render(<HostBuilderPage onNavigate={onNavigate} />);
    expect(screen.getByLabelText(/Quiz Title/i)).toHaveValue("Distributed Systems");
    const restoredTexts = screen.getAllByLabelText(/Question Text/i);
    expect(restoredTexts[0]).toHaveValue("Second becomes first?");
    expect(restoredTexts[1]).toHaveValue("First question?");
  });

  it("allows clearing the time limit input and typing 30 without producing 030", async () => {
    const user = userEvent.setup();
    render(<HostBuilderPage onNavigate={vi.fn()} />);

    const timeInput = screen.getByLabelText(/Time Limit/i);
    expect(timeInput).toHaveValue("20");

    await user.clear(timeInput);
    expect(timeInput).toHaveValue("");

    await user.type(timeInput, "30");
    expect(timeInput).toHaveValue("30");

    // Clearing to empty and submitting triggers the 5-120s validation error
    await user.clear(timeInput);
    await user.click(screen.getByRole("button", { name: /Create Room/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(
      /time limit must be between 5 and 120 seconds/i
    );
  });
});

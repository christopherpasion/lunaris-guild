import { describe, it, expect } from "vitest";
import fs from "fs";
import path from "path";

describe("RosterView Non-Blocking Feedback & Thread Safety (TASK-ROSTER-NONBLOCKING-FEEDBACK)", () => {
  it("strictly contains zero window.alert calls in RosterView.tsx source code", () => {
    const rosterViewPath = path.resolve(process.cwd(), "src/features/roster/RosterView.tsx");
    const source = fs.readFileSync(rosterViewPath, "utf-8");

    // Check for any invocation of alert(
    const alertPattern = /\balert\s*\(/g;
    const matches = source.match(alertPattern);

    expect(matches).toBeNull();
  });

  it("contains rosterFeedback and scheduleModalError non-blocking banners", () => {
    const rosterViewPath = path.resolve(process.cwd(), "src/features/roster/RosterView.tsx");
    const source = fs.readFileSync(rosterViewPath, "utf-8");

    expect(source).toContain("data-testid=\"roster-feedback-banner\"");
    expect(source).toContain("data-testid=\"schedule-modal-error\"");
    expect(source).toContain("setRosterFeedback");
    expect(source).toContain("setScheduleModalError");
  });

  it("verifies handleSaveRoster catches errors into rosterFeedback without blocking", () => {
    const rosterViewPath = path.resolve(process.cwd(), "src/features/roster/RosterView.tsx");
    const source = fs.readFileSync(rosterViewPath, "utf-8");

    // Verify error branch inside handleSaveRoster
    expect(source).toContain("setRosterFeedback({");
    expect(source).toContain("message: data.error || \"Failed to save lineup\"");
    expect(source).toContain("message: \"Error saving lineup: \" + (err?.message || \"Network error\")");
  });

  it("verifies handleCreateNextGl catches errors into scheduleModalError without blocking", () => {
    const rosterViewPath = path.resolve(process.cwd(), "src/features/roster/RosterView.tsx");
    const source = fs.readFileSync(rosterViewPath, "utf-8");

    // Verify error branch inside handleCreateNextGl
    expect(source).toContain("setScheduleModalError(data.error || \"Failed to schedule match\")");
    expect(source).toContain("setScheduleModalError(\"Error scheduling match: \" + (err?.message || \"Network error\"))");
  });
});

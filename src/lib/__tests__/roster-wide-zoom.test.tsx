import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { RosterView } from "@/src/features/roster/RosterView";
import { createEmptyRosterTemplate } from "@/src/lib/roster";

describe("Wide Google-Sheets-Style Roster View (Side-by-Side All + Bounded Zoom + GL/Siege)", () => {
  it("expands LunarisCommandCenter container to max-w-none only on the roster tab", () => {
    const commandCenterSource = fs.readFileSync(
      path.resolve(process.cwd(), "src/components/LunarisCommandCenter.tsx"),
      "utf8"
    );
    expect(commandCenterSource).toContain('activeView === "roster" ? "max-w-none" : "max-w-[1800px]"');
  });

  it("renders Elite and Sub side-by-side in All view (4+6 bounded columns in GL) with Fit zoom and clean labels", () => {
    const template = createEmptyRosterTemplate();
    const glHtml = renderToStaticMarkup(
      React.createElement(RosterView, {
        guildMembers: [],
        classBenchmarks: [],
        guildEvents: [],
        rosters: template,
        setRosters: () => {},
        rosterLocked: false,
        setRosterLocked: () => {},
        warMode: "GL"
      })
    );

    expect(glHtml).toContain('data-testid="roster-team-filter"');
    expect(glHtml).toContain('data-testid="roster-zoom-controls"');
    expect(glHtml).toContain('data-testid="roster-zoom-board"');
    expect(glHtml).toContain("lg:w-max");
    expect(glHtml).toContain("lg:grid-cols-[max-content_max-content]");
    expect(glHtml).toContain("lg:grid-cols-[repeat(4,184px)]");
    expect(glHtml).toContain("lg:grid-cols-[repeat(6,184px)]");
    expect(glHtml).toContain("Fit");

    // Ensure button labels remain clean (no "Side-by-Side" or "(4x3)"/"(6x3)" text)
    expect(glHtml).not.toContain("Side-by-Side");
    expect(glHtml).not.toContain("(4x3)");
    expect(glHtml).not.toContain("(6x3)");
  });

  it("renders Elite and Sub side-by-side in Siege / WOE mode (3+6 bounded columns across 4 rows)", () => {
    const template = createEmptyRosterTemplate();
    const woeHtml = renderToStaticMarkup(
      React.createElement(RosterView, {
        guildMembers: [],
        classBenchmarks: [],
        guildEvents: [],
        rosters: template,
        setRosters: () => {},
        rosterLocked: false,
        setRosterLocked: () => {},
        warMode: "WOE"
      })
    );

    expect(woeHtml).toContain("WOE RAID ELITE 1");
    expect(woeHtml).toContain("WOE RAID ELITE 2");
    expect(woeHtml).toContain("WOE SUB RAID 1");
    expect(woeHtml).toContain("WOE SUB RAID 2");
    expect(woeHtml).toContain("lg:grid-cols-[max-content_max-content]");
    expect(woeHtml).toContain("lg:grid-cols-[repeat(3,184px)]");
    expect(woeHtml).toContain("lg:grid-cols-[repeat(6,184px)]");
  });

  it("uses v2 zoom/fit keys and removes the max-h-[74vh] outer scroll trap from RosterView", () => {
    const rosterSource = fs.readFileSync(
      path.resolve(process.cwd(), "src/features/roster/RosterView.tsx"),
      "utf8"
    );
    expect(rosterSource).not.toContain("max-h-[74vh]");
    expect(rosterSource).toContain("lunaris.roster.teamFilter.v2");
    expect(rosterSource).toContain("lunaris.roster.fitZoom.v2");
    expect(rosterSource).toContain("lunaris.roster.zoom.v2");
  });
});

import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { RosterView } from "@/src/features/roster/RosterView";
import { createEmptyRosterTemplate } from "@/src/lib/roster";

describe("Wide Google-Sheets-Style Roster View (GL & Siege / WOE + Zoom)", () => {
  it("expands LunarisCommandCenter container to max-w-none only on the roster tab", () => {
    const commandCenterSource = fs.readFileSync(
      path.resolve(process.cwd(), "src/components/LunarisCommandCenter.tsx"),
      "utf8"
    );
    expect(commandCenterSource).toContain('activeView === "roster" ? "max-w-none" : "max-w-[1800px]"');
  });

  it("renders wide 4-column GL Elite and 6-column GL Sub grids with clean All/Elite/Sub and zoom controls", () => {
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
    expect(glHtml).toContain("100%");
    expect(glHtml).toContain("lg:grid-cols-4");
    expect(glHtml).toContain("xl:grid-cols-6");

    // Ensure no verbose jargon was added
    expect(glHtml).not.toContain("Side-by-Side");
    expect(glHtml).not.toContain("(4x3)");
    expect(glHtml).not.toContain("(6x3)");
  });

  it("renders wide 6-column grids in Siege / WOE mode for both 6-squad Elite raids and 9-squad Sub raids", () => {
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
    expect(woeHtml).toContain("xl:grid-cols-6");
  });

  it("removes the max-h-[74vh] outer scroll trap from the main RosterView board", () => {
    const rosterSource = fs.readFileSync(
      path.resolve(process.cwd(), "src/features/roster/RosterView.tsx"),
      "utf8"
    );
    expect(rosterSource).not.toContain("max-h-[74vh]");
    expect(rosterSource).toContain("lunaris.roster.teamFilter.v1");
    expect(rosterSource).toContain("lunaris.roster.zoom.v1");
  });
});

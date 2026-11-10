import React from "react";
import { describe, it, expect, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { LunarisHeader } from "@/src/features/shared/LunarisHeader";

describe("LunarisHeader Navigation Dropdown & Accessibility", () => {
  const mockAdminUser = {
    id: "admin-1",
    role: "admin" as const,
    username: "masterofficer",
    ign: "MasterOfficer",
    mainClass: "High Priest",
    discordId: "123456789012345678",
    discordName: "master_officer",
    email: "admin@lunaris.local",
    canManageAdmins: true
  };

  it("renders the trigger button with valid accessibility attributes in static markup", () => {
    const html = renderToStaticMarkup(
      <LunarisHeader
        activeView="members"
        onViewChange={() => {}}
        authUser={mockAdminUser}
      />
    );

    expect(html).toContain('id="lunaris-nav-trigger"');
    expect(html).toContain('aria-haspopup="menu"');
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain('aria-controls="lunaris-nav-dropdown"');
    expect(html).toContain('aria-label="Select view"');
    expect(html).toContain("Members");
  });

  it("renders desktop navigation links with correct active highlight", () => {
    const html = renderToStaticMarkup(
      <LunarisHeader
        activeView="members"
        onViewChange={() => {}}
        authUser={mockAdminUser}
      />
    );

    // Desktop nav must be present with all required views
    expect(html).toContain("Dashboard");
    expect(html).toContain("Members");
    expect(html).toContain("Benchmarks");
    expect(html).toContain("Attendance");
    expect(html).toContain("Roster");
    expect(html).toContain("Auction");
    expect(html).toContain("Admins");

    // Members should have active border styling
    expect(html).toContain("border-relic-500/55 bg-blue-500/20 text-blue-100");
  });

  it("does not render admin view when user is not authorized", () => {
    const mockRegularUser = {
      ...mockAdminUser,
      role: "member" as const,
      canManageAdmins: false
    };

    const html = renderToStaticMarkup(
      <LunarisHeader
        activeView="dashboard"
        onViewChange={() => {}}
        authUser={mockRegularUser}
      />
    );

    // Admins link must not be rendered in desktop nav
    expect(html).not.toContain("Admins");
  });
});

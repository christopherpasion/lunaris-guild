import fs from "node:fs";
import path from "node:path";
import React from "react";
import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { AuthUser } from "@/src/lib/auth";
import { StandaloneAuctionView } from "@/src/components/StandaloneAuctionView";

vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: any) => React.createElement("a", { href, ...props }, children)
}));

describe("Standalone /auction Page & View", () => {
  it("app/auction/page.tsx mirrors /cz auth gate with redirectPath='/auction'", () => {
    const pageSource = fs.readFileSync(path.resolve(process.cwd(), "app/auction/page.tsx"), "utf8");
    expect(pageSource).toContain('fetch("/api/auth/me"');
    expect(pageSource).toContain('redirectPath="/auction"');
    expect(pageSource).toContain("StandaloneAuctionView");
  });

  it("renders standalone member-focused header, quota strip, and Request Auction Item CTA without admin Award controls", () => {
    const memberUser: AuthUser = {
      id: "u-mem-1",
      username: "rzieh",
      ign: "Heiz666",
      discordId: "1552618751713878090",
      discordName: "rzieh",
      role: "member"
    };

    const html = renderToStaticMarkup(
      React.createElement(StandaloneAuctionView, {
        currentUser: memberUser,
        onSignOut: vi.fn()
      })
    );

    expect(html).toContain("GUILD AUCTION");
    expect(html).toContain("Heiz666");
    expect(html).toContain("Request Auction Item");
    expect(html).toContain("Portal");
    expect(html).toContain("Sign Out");
    expect(html).toContain("Switch to Cream Mode");
    expect(html).toContain("/lunaris-logo-transparent.png");
    expect(html).not.toContain("/lunaris-logo.png");
    expect(html).not.toContain("Confirm Award");
    expect(html).not.toContain("Award 1u");
  });

  it("keeps /auction strictly member-focused and compact (row-synced top-5 collapsible queue cards, custom dropdowns, ThemeToggle, no /api/auction/award or /api/auction/priority calls)", () => {
    const viewSource = fs.readFileSync(
      path.resolve(process.cwd(), "src/components/StandaloneAuctionView.tsx"),
      "utf8"
    );
    const adminAuctionSource = fs.readFileSync(
      path.resolve(process.cwd(), "src/features/auction/AuctionView.tsx"),
      "utf8"
    );
    expect(viewSource).toContain('"/lunaris-logo-transparent.png"');
    expect(viewSource).not.toContain('"/lunaris-logo.png"');
    expect(viewSource).toContain("<ThemeToggle />");
    expect(viewSource).not.toContain("<select");
    expect(viewSource).toContain("toggleExpandRow");
    expect(viewSource).toContain("Math.floor(itemIndex / cols) * cols");
    expect(viewSource).not.toContain("max-h-60");
    expect(adminAuctionSource).toContain("Math.floor(idx / cols) * cols");
    expect(viewSource).toContain("item.bidders.slice(0, 5)");
    expect(viewSource).toContain("xl:grid-cols-3");
    expect(viewSource).toContain("Show all ${item.bidders.length} bidders");
    expect(viewSource).toContain('"/api/auction/queue"');
    expect(viewSource).toContain('"/api/member/auction/request"');
    expect(viewSource).toContain('"/api/member/auction/cancel"');
    expect(viewSource).not.toContain("/api/auction/award");
    expect(viewSource).not.toContain("/api/auction/priority");
  });
});

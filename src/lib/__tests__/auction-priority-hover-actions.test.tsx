import fs from "node:fs";
import path from "node:path";
import React from "react";
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { AuctionView } from "@/src/features/auction/AuctionView";

describe("AuctionView Priority Order Roster-Style Hover Action Icons", () => {
  const auctionViewPath = path.resolve(process.cwd(), "src/features/auction/AuctionView.tsx");

  it("renders AuctionView initial shell cleanly via SSR markup", () => {
    const html = renderToStaticMarkup(React.createElement(AuctionView, { guildMembers: [] }));
    expect(html).toContain("Live Items");
    expect(html).toContain("Priority Queue");
    expect(html).toContain("Loot Wins");
  });

  it("replaces permanent Award/Pass/Cancel text pills with Roster-style hover/focus-within icon tray and touch fallback", () => {
    const source = fs.readFileSync(auctionViewPath, "utf8");

    // 1. Bidder row uses group/bidder and full IGN tooltip
    expect(source).toContain("group/bidder flex items-center justify-between");
    expect(source).toContain('title={fullIgnLabel}');

    // 2. Hover-capable pointers collapse tray at rest and reveal on row hover or keyboard focus-within,
    // while touch devices keep compact icon tray accessible
    expect(source).toContain("max-w-[104px] opacity-100 ml-1");
    expect(source).toContain("[@media(hover:hover)]:max-w-0");
    expect(source).toContain("[@media(hover:hover)]:opacity-0");
    expect(source).toContain("[@media(hover:hover)]:group-hover/bidder:max-w-[96px]");
    expect(source).toContain("[@media(hover:hover)]:group-hover/bidder:opacity-100");
    expect(source).toContain("[@media(hover:hover)]:group-focus-within/bidder:max-w-[96px]");
    expect(source).toContain("[@media(hover:hover)]:group-focus-within/bidder:opacity-100");

    // 3. Semantic square icon buttons with accessible aria-label + title tooltips
    expect(source).toContain("aria-label={awardLabel}");
    expect(source).toContain("title={awardLabel}");
    expect(source).toContain('<Trophy className="h-3.5 w-3.5" />');

    expect(source).toContain("aria-label={passLabel}");
    expect(source).toContain("title={passLabel}");
    expect(source).toContain('<SkipForward className="h-3.5 w-3.5" />');

    expect(source).toContain("aria-label={cancelLabel}");
    expect(source).toContain("title={cancelLabel}");
    expect(source).toContain('<X className="h-3.5 w-3.5" />');

    // 4. Inline row text labels removed so IGNs are not truncated at rest
    expect(source).not.toContain("<span>Award</span>");
    expect(source).not.toContain("<span>Pass</span>");
    expect(source).not.toContain("<span>Cancel</span>");
  });
});

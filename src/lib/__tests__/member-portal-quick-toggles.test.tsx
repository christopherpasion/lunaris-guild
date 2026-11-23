import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

describe("Member Portal Quick Capability Toggles (Ultimate / Hydra / Skel Worker)", () => {
  it("exposes handleQuickToggleCapability with partial POST /api/member/stats update and canEditStats guard", () => {
    const source = fs.readFileSync(
      path.resolve(process.cwd(), "src/components/MemberPortalView.tsx"),
      "utf8"
    );

    expect(source).toContain("const handleQuickToggleCapability = async");
    expect(source).toContain('if (!canEditStats || togglingCapability || !currentMember) return;');
    expect(source).toContain("stats: {}");
    expect(source).toContain('fetch("/api/member/stats"');
    expect(source).toContain("aria-pressed={active}");
    expect(source).toContain("onClick={() => void handleQuickToggleCapability(field)}");
    expect(source).toContain('field: "hasUltimate"');
    expect(source).toContain('field: "hasHydra"');
    expect(source).toContain('field: "hasSkelWorker"');
  });
});

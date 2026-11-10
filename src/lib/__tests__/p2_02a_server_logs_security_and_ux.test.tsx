import { describe, it, expect, vi, beforeEach } from "vitest";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import {
  ServerLogsView,
  maskIpAddress,
  sanitizeCsvCell,
  formatTimeAgo,
  formatFullTimestamp,
  formatActionLabel
} from "@/src/components/ServerLogsView";

describe("TASK-P2-02 Step 2.2A — Server Logs Security, Privacy & UX (Batches 21–22)", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  describe("B21-F01: CSV Export Security & Formula Injection Neutralization", () => {
    it("neutralizes standard formula injection prefixes (=, +, -, @, \\t, \\r)", () => {
      expect(sanitizeCsvCell("=1+1")).toBe('"\'=1+1"');
      expect(sanitizeCsvCell("+2+2")).toBe('"\' +2+2"'.replace(" +2+2", "+2+2"));
      expect(sanitizeCsvCell("-3-3")).toBe('"\' -3-3"'.replace(" -3-3", "-3-3"));
      expect(sanitizeCsvCell("@SUM(A1:A10)")).toBe('"\'@SUM(A1:A10)"');
      expect(sanitizeCsvCell("\t=cmd")).toBe('"\'\t=cmd"');
      expect(sanitizeCsvCell("\r+cmd")).toBe('"\'\r+cmd"');
    });

    it("neutralizes formula injection hidden behind leading whitespace or control characters", () => {
      expect(sanitizeCsvCell("   =1+1")).toBe('"\'   =1+1"');
      expect(sanitizeCsvCell("\t  @HYPERLINK(\"http://evil.com\")")).toBe('"\'\t  @HYPERLINK(""http://evil.com"")"');
      expect(sanitizeCsvCell("  -2+5")).toBe('"\'  -2+5"');
    });

    it("escapes quotes according to RFC 4180 and preserves multiline content with commas", () => {
      const input = 'Guild "Lunaris", Rank #1\nLine 2';
      const sanitized = sanitizeCsvCell(input);
      expect(sanitized).toBe('"Guild ""Lunaris"", Rank #1\nLine 2"');
    });

    it("handles hashtag # characters without URL truncation", () => {
      const input = "#guild-auction channel event #42";
      const sanitized = sanitizeCsvCell(input);
      expect(sanitized).toBe('"#guild-auction channel event #42"');
    });

    it("masks client IP addresses in exported data by default", () => {
      expect(sanitizeCsvCell("192.168.1.100", true)).toBe('"192.168.•••.•••"');
      expect(sanitizeCsvCell("::ffff:192.0.2.1", true)).toBe('"::ffff:192.0.•••.•••"');
      expect(sanitizeCsvCell("2001:db8::1", true)).toBe('"2001:db8:••••:••••"');
    });

    it("stringifies and escapes nested JSON objects and details", () => {
      const details = { reason: 'User requested "VIP" access', amount: 50 };
      const sanitized = sanitizeCsvCell(details);
      expect(sanitized).toContain('""reason"":""User requested \\""VIP\\"" access""');
      expect(sanitized).toContain('""amount"":50');
    });
  });

  describe("B21-F03: Client IP Privacy & Address Masking", () => {
    it("masks standard IPv4 addresses", () => {
      expect(maskIpAddress("192.168.1.50")).toBe("192.168.•••.•••");
      expect(maskIpAddress("10.0.0.1")).toBe("10.0.•••.•••");
      expect(maskIpAddress("172.16.254.1")).toBe("172.16.•••.•••");
    });

    it("masks IPv4-mapped IPv6 addresses accurately", () => {
      expect(maskIpAddress("::ffff:192.0.2.1")).toBe("::ffff:192.0.•••.•••");
      expect(maskIpAddress("::ffff:10.5.20.100")).toBe("::ffff:10.5.•••.•••");
      expect(maskIpAddress("::ffff:custom")).toBe("::ffff:••••:••••");
    });

    it("masks standard IPv6 addresses", () => {
      expect(maskIpAddress("2001:0db8:85a3:0000:0000:8a2e:0370:7334")).toBe("2001:0db8:••••:••••");
      expect(maskIpAddress("fe80::1ff:fe23:4567:890a")).toBe("fe80::••••:••••");
    });

    it("handles null, undefined, unknown, and malformed IP strings", () => {
      expect(maskIpAddress(null)).toBe("—");
      expect(maskIpAddress(undefined)).toBe("—");
      expect(maskIpAddress("Unknown")).toBe("—");
      expect(maskIpAddress("")).toBe("—");
      expect(maskIpAddress("invalid_ip")).toBe("••••••••");
    });
  });

  describe("B21-F04: Time Formatting & Timezone Boundary Safety", () => {
    it("handles null, empty, and invalid date strings without crashing or producing NaN", () => {
      expect(formatTimeAgo("")).toBe("—");
      expect(formatTimeAgo("invalid-iso-string")).toBe("Unknown");
      expect(formatFullTimestamp("")).toBe("—");
      expect(formatFullTimestamp("garbage_date")).toBe("Invalid Date");
    });

    it("handles minor future clock skew gracefully without negative seconds", () => {
      const futureDate = new Date(Date.now() + 15000).toISOString(); // 15 seconds into future
      expect(formatTimeAgo(futureDate)).toBe("Just now");
    });

    it("formats relative past intervals correctly", () => {
      const now = Date.now();
      expect(formatTimeAgo(new Date(now - 10000).toISOString())).toBe("Just now");
      expect(formatTimeAgo(new Date(now - 120000).toISOString())).toBe("2m ago");
      expect(formatTimeAgo(new Date(now - 7200000).toISOString())).toBe("2h ago");
      expect(formatTimeAgo(new Date(now - 172800000).toISOString())).toBe("2d ago");
    });

    it("formats full timestamp with explicit UTC notation", () => {
      const iso = "2026-10-31T12:30:45.000Z";
      expect(formatFullTimestamp(iso)).toBe("2026-10-31 12:30:45 UTC");
    });
  });

  describe("B21-F05: Action Label Formatting & Mobile UX", () => {
    it("formats known action codes into readable human labels", () => {
      expect(formatActionLabel("NAVIGATE_TAB")).toBe("Navigated to Tab");
      expect(formatActionLabel("PORTAL_STAT_SAVED")).toBe("Saved Member Stats");
      expect(formatActionLabel("LOGIN_SUCCESS")).toBe("Successful Login");
      expect(formatActionLabel("LOGIN_FAILED")).toBe("Failed Login Attempt");
      expect(formatActionLabel("ROSTER_SAVED")).toBe("Saved Roster Configuration");
    });

    it("falls back to spaced capitalization for unknown actions", () => {
      expect(formatActionLabel("CUSTOM_ADMIN_TRIGGER")).toBe("CUSTOM ADMIN TRIGGER");
    });
  });

  describe("B21-F02 & B21-F05: Component Static Semantics & ARIA Attributes", () => {
    it("renders with accessible ARIA attributes across search, filters, pagination, and status labels", () => {
      const html = renderToStaticMarkup(<ServerLogsView />);

      // Search input has proper accessible label
      expect(html).toContain('id="server-logs-search"');
      expect(html).toContain('aria-label="Search audit logs by actor, target, action, or IP"');

      // Time range select has accessible label and linkage
      expect(html).toContain('id="server-logs-timerange"');
      expect(html).toContain('aria-label="Filter logs by time range"');

      // Category tabs have tablist and role="tab"
      expect(html).toContain('role="tablist"');
      expect(html).toContain('role="tab"');

      // Live auto-refresh has aria-pressed
      expect(html).toContain('aria-pressed="true"');

      // Screen-reader announcer has aria-live="polite"
      expect(html).toContain('aria-live="polite"');

      // System pulse cards show Roster Actions and Auction Actions (B21-F05)
      expect(html).toContain("Roster Actions");
      expect(html).toContain("Auction Actions");

      // Explicit export scope button present (B21-F01/B21-F02)
      expect(html).toContain("Export Page (0)");

      // Pagination controls present (B21-F02)
      expect(html).toContain('aria-label="First page"');
      expect(html).toContain('aria-label="Previous page"');
      expect(html).toContain('aria-label="Next page"');
      expect(html).toContain('aria-label="Last page"');
      expect(html).toContain("Page 1 of 1");
    });
  });
  describe("Client IP Privacy & GodAdmin-Only Restriction", () => {
    it("omits Client IP inspection elements for SuperAdmin and regular members", () => {
      const superAdminUser = {
        id: "sa-1",
        username: "superadmin_user",
        ign: "SuperAdmin",
        discordId: "123456",
        discordName: "sa#0001",
        role: "superadmin" as const,
      };

      const html = renderToStaticMarkup(<ServerLogsView authUser={superAdminUser} />);
      expect(html).not.toContain("Client IP:");
      expect(html).not.toContain("Reveal full IP address");
      expect(html).not.toContain("Hide full IP address");
    });

    it("omits Client IP inspection elements when authUser is null or undefined (fail-closed)", () => {
      const html = renderToStaticMarkup(<ServerLogsView />);
      expect(html).not.toContain("Client IP:");
      expect(html).not.toContain("Reveal full IP address");
      expect(html).not.toContain("Hide full IP address");
    });
  });
});

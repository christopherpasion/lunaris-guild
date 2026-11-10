import fs from "fs";
import path from "path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  createSessionToken,
  validateServerSession
} from "@/src/lib/auth";
import {
  getTelemetry,
  setTelemetryAuthenticated,
  trackActivity
} from "@/src/lib/telemetry";

function collectTsxFiles(dir: string, out: string[] = []): string[] {
  if (!fs.existsSync(dir)) return out;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === "__tests__" || entry.name === "node_modules" || entry.name === ".next") {
      continue;
    }
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      collectTsxFiles(full, out);
    } else if (entry.isFile() && /\.(tsx|jsx)$/.test(entry.name)) {
      out.push(full);
    }
  }
  return out;
}

function scanJsxOpeningTags(source: string, tagRegex: RegExp) {
  const results: Array<{ tag: string; start: number; end: number; attrs: string; line: number }> = [];
  let pos = 0;
  while (pos < source.length) {
    const sub = source.slice(pos);
    const m = tagRegex.exec(sub);
    if (!m) break;
    const start = pos + m.index;
    const tag = m[1];
    let i = pos + m.index + m[0].length;
    let depth = 0;
    let inStr: string | null = null;
    while (i < source.length) {
      const ch = source[i];
      if (inStr) {
        if (ch === "\\") {
          i += 2;
          continue;
        }
        if (ch === inStr) {
          inStr = null;
        }
      } else {
        if (ch === '"' || ch === "'" || ch === "`") {
          inStr = ch;
        } else if (ch === "{") {
          depth++;
        } else if (ch === "}") {
          depth = Math.max(0, depth - 1);
        } else if (ch === ">" && depth === 0) {
          break;
        }
      }
      i++;
    }
    const attrs = source.slice(pos + m.index + m[0].length, i);
    const line = source.slice(0, start).split("\n").length;
    results.push({ tag, start, end: i, attrs, line });
    pos = i + 1;
  }
  return results;
}

describe("Form Accessibility, Password Eye CSS, Telemetry Auth Gate & Non-Roster SuperAdmin Guild Scope", () => {
  const repoRoot = process.cwd();

  it("suppresses duplicate Microsoft Edge password reveal/clear icons in app/globals.css", () => {
    const css = fs.readFileSync(path.join(repoRoot, "app", "globals.css"), "utf8");
    expect(css).toContain("input::-ms-reveal");
    expect(css).toContain("input::-ms-clear");
    expect(css).toMatch(/input::-ms-reveal[\s\S]*?display:\s*none/);
  });

  it("enforces id, name, valid <label> / aria-label associations, and unique static IDs across all TSX files", () => {
    const files = [
      ...collectTsxFiles(path.join(repoRoot, "app")),
      ...collectTsxFiles(path.join(repoRoot, "src"))
    ];
    expect(files.length).toBeGreaterThan(10);

    const violations: string[] = [];

    for (const filePath of files) {
      const rel = path.relative(repoRoot, filePath);
      const text = fs.readFileSync(filePath, "utf8");

      const staticFors = new Set<string>();
      for (const m of text.matchAll(/\bhtmlFor=["']([^"']+)["']/g)) {
        staticFors.add(m[1]);
      }

      const staticIds = new Map<string, number[]>();
      for (const m of text.matchAll(/\bid=["']([^"']+)["']/g)) {
        const idx = m.index ?? 0;
        const ln = text.slice(0, idx).split("\n").length;
        const arr = staticIds.get(m[1]) ?? [];
        arr.push(ln);
        staticIds.set(m[1], arr);
      }
      for (const [idVal, lines] of staticIds.entries()) {
        if (lines.length > 1) {
          violations.push(`${rel}: duplicate static id="${idVal}" at lines ${lines.join(", ")}`);
        }
      }

      const labelTags = scanJsxOpeningTags(text, /<(label)\b/);
      const labelRanges: Array<[number, number]> = [];
      for (const lbl of labelTags) {
        const hasFor = /\bhtmlFor\s*=/.test(lbl.attrs);
        const isSelfClosing = lbl.attrs.trimEnd().endsWith("/");
        const closeIdx = !isSelfClosing ? text.indexOf("</label>", lbl.end) : -1;
        if (closeIdx !== -1) {
          labelRanges.push([lbl.end, closeIdx]);
        }
        const inner = closeIdx !== -1 ? text.slice(lbl.end + 1, closeIdx) : "";
        const wrapsControl = /<(input|select|textarea)\b/.test(inner);
        if (!hasFor && !wrapsControl) {
          violations.push(`${rel}:L${lbl.line} <label> has neither htmlFor nor a wrapped form control`);
        }
        const staticForMatch = /\bhtmlFor=["']([^"']+)["']/.exec(lbl.attrs);
        if (staticForMatch && !staticIds.has(staticForMatch[1])) {
          violations.push(`${rel}:L${lbl.line} <label htmlFor="${staticForMatch[1]}"> has no matching static id`);
        }
      }

      const controlTags = scanJsxOpeningTags(text, /<(input|select|textarea)\b/);
      for (const ctrl of controlTags) {
        if (!/\bid\s*=/.test(ctrl.attrs)) {
          violations.push(`${rel}:L${ctrl.line} <${ctrl.tag}> missing id attribute`);
        }
        if (!/\bname\s*=/.test(ctrl.attrs)) {
          violations.push(`${rel}:L${ctrl.line} <${ctrl.tag}> missing name attribute`);
        }
        const hasAria = /\baria-label(?:ledby)?\s*=/.test(ctrl.attrs);
        const isWrapped = labelRanges.some(([a, b]) => ctrl.start > a && ctrl.start < b);
        const staticIdMatch = /\bid=["']([^"']+)["']/.exec(ctrl.attrs);
        const hasStaticFor = Boolean(staticIdMatch && staticFors.has(staticIdMatch[1]));
        const beforeCtx = text.slice(Math.max(0, ctrl.start - 600), ctrl.start);
        const hasDynamicFor = beforeCtx.includes("htmlFor={");
        if (!hasAria && !isWrapped && !hasStaticFor && !hasDynamicFor) {
          violations.push(`${rel}:L${ctrl.line} <${ctrl.tag}> missing associated <label> or aria-label`);
        }
      }
    }

    expect(violations).toEqual([]);
  });

  describe("TelemetryManager authentication gate", () => {
    const origWindow = (globalThis as any).window;
    const origFetch = globalThis.fetch;

    beforeEach(() => {
      (globalThis as any).window = { addEventListener: vi.fn() };
      setTelemetryAuthenticated(false);
    });

    afterEach(() => {
      setTelemetryAuthenticated(false);
      (globalThis as any).window = origWindow;
      globalThis.fetch = origFetch;
      vi.restoreAllMocks();
    });

    it("drops unauthenticated telemetry events so login page never triggers POST /api/telemetry/activity 401", () => {
      const fetchSpy = vi.fn().mockResolvedValue({ ok: true });
      globalThis.fetch = fetchSpy as any;

      trackActivity("NAVIGATE_TAB", "dashboard");
      getTelemetry().flush(false);
      expect(fetchSpy).not.toHaveBeenCalled();

      setTelemetryAuthenticated(true);
      trackActivity("VIEW_MEMBER_DETAILS", "Joshii");
      getTelemetry().flush(false);
      expect(fetchSpy).toHaveBeenCalledTimes(1);
      expect(fetchSpy.mock.calls[0][0]).toBe("/api/telemetry/activity");
    });
  });

  describe("validateServerSession non-roster SuperAdmin canonical guildId resolution", () => {
    const origEnv = { ...process.env };

    beforeEach(() => {
      process.env.SESSION_SECRET_KEY = "a".repeat(64);
      process.env.DISCORD_BOT_TOKEN = "mock-bot-token";
      process.env.DISCORD_GUILD_ID = "1313387745241989181";
      process.env.OFFICER_ROLE_ID = "1313389172643463209";
    });

    afterEach(() => {
      process.env = { ...origEnv };
      vi.restoreAllMocks();
    });

    it("populates verifiedUser.guildId from canonical non-duplicate guild when admitted SuperAdmin has member === null", async () => {
      const canonicalGuildUuid = "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0";
      const token = createSessionToken(
        {
          id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
          username: "meowi",
          ign: "meowi",
          discordId: "233825012019232768",
          discordName: "meowi",
          role: "superadmin",
          sessionVersion: 1
        },
        1
      );

      vi.spyOn(globalThis, "fetch").mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => ({
          user: { id: "233825012019232768", username: "meowi" },
          roles: ["1313389172643463209"]
        })
      } as any);

      const mockDb = {
        from: vi.fn((table: string) => {
          if (table === "web_accounts") {
            const chain: any = {
              select: () => chain,
              eq: () => chain,
              limit: () => chain,
              maybeSingle: async () => ({
                data: {
                  id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
                  username: "meowi",
                  ign: "meowi",
                  discord_id: "233825012019232768",
                  discord_name: "meowi",
                  role: "superadmin",
                  session_version: 1,
                  revoked_jtis: []
                },
                error: null
              }),
              update: () => ({ eq: async () => ({ error: null }) })
            };
            return chain;
          }
          if (table === "members") {
            const chain: any = {
              select: () => chain,
              eq: () => chain,
              ilike: () => chain,
              limit: () => chain,
              maybeSingle: async () => ({ data: null, error: null })
            };
            return chain;
          }
          if (table === "guilds") {
            let excludedDuplicate = false;
            const chain: any = {
              select: () => chain,
              not: (_col: string, _op: string, val: string) => {
                if (val.includes("__duplicate_")) excludedDuplicate = true;
                return chain;
              },
              order: () => chain,
              limit: () => chain,
              maybeSingle: async () => ({
                data: excludedDuplicate
                  ? { id: canonicalGuildUuid, name: "LUNARIS" }
                  : { id: "c8b50420-5b10-4726-baea-ec22abf0ea42", name: "LUNARIS__duplicate_c8b50420" },
                error: null
              })
            };
            return chain;
          }
          throw new Error(`Unexpected table ${table}`);
        })
      };

      const result = await validateServerSession({
        token,
        supabaseClient: mockDb,
        requireAdmin: true,
        cacheTtlMs: 0
      });

      expect(result.ok).toBe(true);
      expect(result.member).toBeNull();
      expect(result.user?.role).toBe("superadmin");
      expect(result.user?.guildId).toBe(canonicalGuildUuid);
    });
  });
});

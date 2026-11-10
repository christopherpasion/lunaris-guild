import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

const createClientMock = vi.fn((url: string, key: string, options?: unknown) => ({
  __mockUrl: url,
  __mockKey: key,
  __mockOptions: options,
}));

vi.mock("@supabase/supabase-js", () => ({
  createClient: createClientMock,
}));

const ENV_KEYS = [
  "NODE_ENV",
  "SUPABASE_URL",
  "SUPABASE_KEY",
  "SUPABASE_SERVICE_ROLE_KEY",
  "NEXT_PUBLIC_SUPABASE_URL",
  "NEXT_PUBLIC_SUPABASE_ANON_KEY",
] as const;

describe("src/lib/supabase.ts trust-boundary isolation (B02-F06)", () => {
  const envMap = process.env as Record<string, string | undefined>;
  const originalEnv: Record<string, string | undefined> = {};
  const hadWindow = "window" in globalThis;
  const originalWindow = (globalThis as any).window;

  beforeEach(() => {
    vi.resetModules();
    createClientMock.mockClear();
    for (const k of ENV_KEYS) {
      originalEnv[k] = envMap[k];
      delete envMap[k];
    }
    delete (globalThis as any).window;
  });

  afterEach(() => {
    for (const k of ENV_KEYS) {
      if (originalEnv[k] === undefined) {
        delete envMap[k];
      } else {
        envMap[k] = originalEnv[k];
      }
    }
    if (hadWindow) {
      (globalThis as any).window = originalWindow;
    } else {
      delete (globalThis as any).window;
    }
    vi.restoreAllMocks();
  });

  it("prioritizes SUPABASE_SERVICE_ROLE_KEY over anon/generic keys on server runtimes", async () => {
    process.env.SUPABASE_URL = "https://example-srv.supabase.co";
    process.env.NEXT_PUBLIC_SUPABASE_URL = "https://example-pub.supabase.co";
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = "test-anon-key";
    process.env.SUPABASE_KEY = "test-generic-key";
    process.env.SUPABASE_SERVICE_ROLE_KEY = "test-service-role-key";

    const mod = await import("@/src/lib/supabase");

    expect(mod.isSupabaseServiceRoleConfigured).toBe(true);
    expect(mod.supabaseAdmin).not.toBeNull();
    expect(mod.supabase).toBe(mod.supabaseAdmin);
    expect((mod.supabase as any).__mockUrl).toBe("https://example-srv.supabase.co");
    expect((mod.supabase as any).__mockKey).toBe("test-service-role-key");
    expect((mod.supabase as any).__mockOptions).toEqual({
      auth: {
        persistSession: false,
        autoRefreshToken: false,
        detectSessionInUrl: false,
      },
    });
  });

  it("ignores .env.example placeholder literals and falls back cleanly in dev", async () => {
    envMap.NODE_ENV = "development";
    process.env.SUPABASE_URL = "https://[REF].supabase.co";
    process.env.SUPABASE_SERVICE_ROLE_KEY = "your_supabase_service_role_key_here";
    process.env.NEXT_PUBLIC_SUPABASE_URL = "https://dev-instance.supabase.co";
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = "valid-dev-anon-key";

    const mod = await import("@/src/lib/supabase");

    expect(mod.isSupabaseServiceRoleConfigured).toBe(false);
    expect(mod.supabaseAdmin).toBeNull();
    expect(mod.supabase).not.toBeNull();
    expect((mod.supabase as any).__mockUrl).toBe("https://dev-instance.supabase.co");
    expect((mod.supabase as any).__mockKey).toBe("valid-dev-anon-key");
  });

  it("never exposes SUPABASE_SERVICE_ROLE_KEY or SUPABASE_KEY in browser contexts", async () => {
    (globalThis as any).window = {};
    process.env.SUPABASE_URL = "https://srv-only.supabase.co";
    process.env.SUPABASE_SERVICE_ROLE_KEY = "secret-service-role-token";
    process.env.SUPABASE_KEY = "secret-generic-token";
    process.env.NEXT_PUBLIC_SUPABASE_URL = "https://public-browser.supabase.co";
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = "public-browser-anon-token";

    const mod = await import("@/src/lib/supabase");

    expect(mod.isSupabaseServiceRoleConfigured).toBe(false);
    expect(mod.supabaseAdmin).toBeNull();
    expect(mod.supabase).not.toBeNull();
    expect((mod.supabase as any).__mockUrl).toBe("https://public-browser.supabase.co");
    expect((mod.supabase as any).__mockKey).toBe("public-browser-anon-token");
  });

  it("emits a redacted production warning when SUPABASE_SERVICE_ROLE_KEY is missing on server", async () => {
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});
    envMap.NODE_ENV = "production";
    process.env.SUPABASE_URL = "https://prod-instance.supabase.co";
    process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = "sensitive-fallback-token-value";

    const mod = await import("@/src/lib/supabase");

    expect(mod.isSupabaseServiceRoleConfigured).toBe(false);
    expect(warnSpy).toHaveBeenCalledTimes(1);
    const loggedMsg = String(warnSpy.mock.calls[0]?.[0] || "");
    expect(loggedMsg).toContain("SUPABASE_SERVICE_ROLE_KEY is not configured");
    expect(loggedMsg).not.toContain("sensitive-fallback-token-value");
  });
});

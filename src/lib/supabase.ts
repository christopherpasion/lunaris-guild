import { createClient, type SupabaseClient } from "@supabase/supabase-js";

function cleanEnvValue(value: string | undefined): string | undefined {
  if (!value) return undefined;
  const trimmed = value.trim();
  if (
    !trimmed ||
    trimmed.startsWith("your_") ||
    trimmed.includes("[REF]") ||
    trimmed === "placeholder"
  ) {
    return undefined;
  }
  return trimmed;
}

const isServerRuntime = typeof window === "undefined";

const publicSupabaseUrl = cleanEnvValue(process.env.NEXT_PUBLIC_SUPABASE_URL);
const publicSupabaseAnonKey = cleanEnvValue(process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY);

const serverSupabaseUrl = isServerRuntime
  ? cleanEnvValue(process.env.SUPABASE_URL) || publicSupabaseUrl
  : undefined;

const serviceRoleKey = isServerRuntime
  ? cleanEnvValue(process.env.SUPABASE_SERVICE_ROLE_KEY)
  : undefined;

const serverFallbackKey = isServerRuntime
  ? cleanEnvValue(process.env.SUPABASE_KEY) || publicSupabaseAnonKey
  : undefined;

// Polyfill WebSocket on server runtimes (Node < 22) to prevent Realtime constructor crashes
if (typeof globalThis.WebSocket === "undefined") {
  class DummyWebSocket {
    constructor() {}
    addEventListener() {}
    removeEventListener() {}
    close() {}
  }
  (globalThis as any).WebSocket = DummyWebSocket;
  if (typeof global !== "undefined") {
    (global as any).WebSocket = DummyWebSocket;
  }
}

const SERVER_AUTH_OPTIONS = {
  auth: {
    persistSession: false,
    autoRefreshToken: false,
    detectSessionInUrl: false,
  },
} as const;

if (
  isServerRuntime &&
  process.env.NODE_ENV === "production" &&
  serverSupabaseUrl &&
  !serviceRoleKey
) {
  console.warn(
    "[Supabase] SUPABASE_SERVICE_ROLE_KEY is not configured on the server; falling back to non-service key. Privileged RLS tables will reject writes."
  );
}

export const isSupabaseServiceRoleConfigured: boolean = Boolean(
  isServerRuntime && serverSupabaseUrl && serviceRoleKey
);

/**
 * Strictly server-only service_role client. Evaluates to null in browser contexts
 * or when SUPABASE_SERVICE_ROLE_KEY is not configured.
 */
export const supabaseAdmin: SupabaseClient | null =
  isServerRuntime && serverSupabaseUrl && serviceRoleKey
    ? createClient(serverSupabaseUrl, serviceRoleKey, SERVER_AUTH_OPTIONS)
    : null;

/**
 * Explicit browser-safe anonymous client factory using only NEXT_PUBLIC_* variables.
 */
export function createBrowserSupabaseClient(): SupabaseClient | null {
  if (!publicSupabaseUrl || !publicSupabaseAnonKey) {
    return null;
  }
  return createClient(publicSupabaseUrl, publicSupabaseAnonKey, {
    auth: { persistSession: false },
  });
}

/**
 * Primary shared Supabase client:
 * - On server runtimes: prefers SUPABASE_SERVICE_ROLE_KEY (supabaseAdmin), falling back to SUPABASE_KEY / NEXT_PUBLIC_SUPABASE_ANON_KEY in unconfigured dev environments.
 * - On browser runtimes: strictly restricted to NEXT_PUBLIC_SUPABASE_URL + NEXT_PUBLIC_SUPABASE_ANON_KEY.
 */
export const supabase: SupabaseClient | null = isServerRuntime
  ? supabaseAdmin ||
    (serverSupabaseUrl && serverFallbackKey
      ? createClient(serverSupabaseUrl, serverFallbackKey, SERVER_AUTH_OPTIONS)
      : null)
  : createBrowserSupabaseClient();

import * as Sentry from "@sentry/nextjs";

const SENSITIVE_HEADER_KEYS = new Set([
  "cookie",
  "set-cookie",
  "authorization",
  "x-csrf-token",
  "x-forwarded-for",
  "x-real-ip",
  "x-vercel-forwarded-for",
  "cf-connecting-ip",
  "true-client-ip",
  "x-client-ip",
  "x-cluster-client-ip",
  "forwarded",
]);

const SENSITIVE_KEY_PATTERN = /(?:password|token|otp|secret|authorization|cookie|session|credential|hash|private_?key|client_?ip|^ip$)/i;

export function scrubSensitiveObject(obj: any, seen = new WeakSet(), depth = 0): any {
  if (obj === null || obj === undefined) return obj;
  if (depth > 6) return "[DEPTH_LIMIT]";
  if (typeof obj === "string") {
    return obj.replace(/(?:password|token|secret)\s*[:=]\s*[^\s&]+/gi, "$1=[REDACTED]");
  }
  if (typeof obj !== "object") {
    return obj;
  }
  if (seen.has(obj)) {
    return "[CIRCULAR]";
  }
  seen.add(obj);

  if (Array.isArray(obj)) {
    return obj.map((item) => scrubSensitiveObject(item, seen, depth + 1));
  }

  const cleaned: Record<string, any> = {};
  for (const [key, val] of Object.entries(obj)) {
    if (SENSITIVE_KEY_PATTERN.test(key)) {
      cleaned[key] = "[REDACTED]";
    } else if (typeof val === "object" && val !== null) {
      cleaned[key] = scrubSensitiveObject(val, seen, depth + 1);
    } else {
      cleaned[key] = val;
    }
  }
  return cleaned;
}

Sentry.init({
  dsn:
    process.env.NEXT_PUBLIC_SENTRY_DSN ||
    "https://c67e6c2406204f65e422923ed4aa709e@o4512384463601664.ingest.us.sentry.io/4512384488374272",
  environment: process.env.NEXT_PUBLIC_VERCEL_ENV || process.env.NODE_ENV || "development",
  tracesSampleRate: process.env.NODE_ENV === "development" ? 1.0 : 0.2,
  beforeSend(event) {
    if (event.user) {
      delete event.user.ip_address;
    }
    if (event.request) {
      delete event.request.cookies;
      delete (event.request as any).env;
      if (event.request.headers) {
        for (const key of Object.keys(event.request.headers)) {
          if (SENSITIVE_HEADER_KEYS.has(key.toLowerCase())) {
            delete event.request.headers[key];
          }
        }
      }
      if (event.request.data) {
        event.request.data = scrubSensitiveObject(event.request.data);
      }
      if (event.request.query_string && typeof event.request.query_string === "string") {
        event.request.query_string = scrubSensitiveObject(event.request.query_string);
      }
    }
    if (event.extra) {
      event.extra = scrubSensitiveObject(event.extra);
    }
    return event;
  },
});

export const onRouterTransitionStart = Sentry.captureRouterTransitionStart;

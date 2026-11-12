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

const EXTENSION_URL_PATTERNS = [
  /^chrome-extension:\/\//i,
  /^moz-extension:\/\//i,
  /^safari-(?:web-)?extension:\/\//i,
  /\/scripts\/inpage\.js/i,
];

function isThirdPartyExtensionEvent(event: Sentry.ErrorEvent): boolean {
  const values = event.exception?.values;
  if (!Array.isArray(values) || values.length === 0) {
    return false;
  }
  const frames = values.flatMap((v) => v.stacktrace?.frames ?? []);
  if (frames.length === 0) {
    return false;
  }
  return frames.every((frame) => {
    const filename = frame.filename || frame.abs_path || "";
    return EXTENSION_URL_PATTERNS.some((pattern) => pattern.test(filename));
  });
}

Sentry.init({
  dsn:
    process.env.NEXT_PUBLIC_SENTRY_DSN ||
    "https://c67e6c2406204f65e422923ed4aa709e@o4512384463601664.ingest.us.sentry.io/4512384488374272",
  environment: process.env.NEXT_PUBLIC_VERCEL_ENV || process.env.NODE_ENV || "development",
  tracesSampleRate: process.env.NODE_ENV === "development" ? 1.0 : 0.2,
  ignoreErrors: [
    /Failed to connect to MetaMask/i,
    /MetaMask extension not found/i,
  ],
  denyUrls: EXTENSION_URL_PATTERNS,
  beforeSend(event) {
    if (isThirdPartyExtensionEvent(event)) {
      return null;
    }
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

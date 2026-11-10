import { NextResponse } from "next/server";

export type JsonObjectParseResult =
  | {
      ok: true;
      data: Record<string, unknown>;
    }
  | {
      ok: false;
      response: NextResponse;
    };

export function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === null || proto === Object.prototype;
}

export const DEFAULT_MAX_JSON_BYTES = 262_144; // 256 KB default limit (CWE-400 mitigation)

/**
 * Safely parses a JSON request body and verifies that the top-level value is a plain object.
 * - Enforces default maximum body size (256 KB) unless overridden.
 * - Rejects malformed JSON syntax with HTTP 400 (`Malformed JSON request body.`).
 * - Rejects empty bodies with HTTP 400 unless `options.allowEmpty === true` (which returns `{}`).
 * - Rejects JSON `null`, arrays, and primitive values with HTTP 400 (`Invalid request payload.`).
 */
export async function parseJsonObjectBody(
  request: Request,
  options?: {
    allowEmpty?: boolean;
    maxBytes?: number;
  }
): Promise<JsonObjectParseResult> {
  const allowEmpty = Boolean(options?.allowEmpty);
  const maxBytes = options?.maxBytes ?? DEFAULT_MAX_JSON_BYTES;

  try {
    const contentLength = request.headers?.get?.("content-length");
    if (contentLength && typeof maxBytes === "number" && maxBytes > 0) {
      const parsedLen = Number.parseInt(contentLength, 10);
      if (!Number.isNaN(parsedLen) && parsedLen > maxBytes) {
        return {
          ok: false,
          response: NextResponse.json(
            { success: false, error: "Request payload exceeds maximum allowed size." },
            { status: 400 }
          )
        };
      }
    }

    if (typeof request.text === "function") {
      const rawText = await request.text();
      if (typeof maxBytes === "number" && maxBytes > 0 && Buffer.byteLength(rawText, "utf8") > maxBytes) {
        return {
          ok: false,
          response: NextResponse.json(
            { success: false, error: "Request payload exceeds maximum allowed size." },
            { status: 400 }
          )
        };
      }
      if (!rawText || rawText.trim().length === 0) {
        if (allowEmpty) {
          return { ok: true, data: {} };
        }
        return {
          ok: false,
          response: NextResponse.json(
            { success: false, error: "Malformed JSON request body." },
            { status: 400 }
          )
        };
      }

      let parsed: unknown;
      try {
        parsed = JSON.parse(rawText);
      } catch {
        return {
          ok: false,
          response: NextResponse.json(
            { success: false, error: "Malformed JSON request body." },
            { status: 400 }
          )
        };
      }

      if (!isPlainObject(parsed)) {
        return {
          ok: false,
          response: NextResponse.json(
            { success: false, error: "Invalid request payload." },
            { status: 400 }
          )
        };
      }

      return { ok: true, data: parsed };
    }

    const parsed = await request.json();
    if (!isPlainObject(parsed)) {
      return {
        ok: false,
        response: NextResponse.json(
          { success: false, error: "Invalid request payload." },
          { status: 400 }
        )
      };
    }
    return { ok: true, data: parsed };
  } catch {
    if (allowEmpty) {
      return { ok: true, data: {} };
    }
    return {
      ok: false,
      response: NextResponse.json(
        { success: false, error: "Malformed JSON request body." },
        { status: 400 }
      )
    };
  }
}

export function isNonEmptyString(
  value: unknown,
  options?: { minLength?: number; maxLength?: number }
): value is string {
  if (typeof value !== "string") {
    return false;
  }
  const trimmed = value.trim();
  const minLength = options?.minLength ?? 1;
  if (trimmed.length < minLength) {
    return false;
  }
  if (typeof options?.maxLength === "number" && trimmed.length > options.maxLength) {
    return false;
  }
  return true;
}

export function isOptionalString(
  value: unknown,
  options?: { maxLength?: number }
): value is string | undefined | null {
  if (value === undefined || value === null) {
    return true;
  }
  if (typeof value !== "string") {
    return false;
  }
  if (typeof options?.maxLength === "number" && value.length > options.maxLength) {
    return false;
  }
  return true;
}

export function isOptionalBoolean(value: unknown): value is boolean | undefined | null {
  return value === undefined || value === null || typeof value === "boolean";
}

export function isStringArray(
  value: unknown,
  options?: { minItems?: number; maxItems?: number; maxItemLength?: number }
): value is string[] {
  if (!Array.isArray(value)) {
    return false;
  }
  const minItems = options?.minItems ?? 0;
  if (value.length < minItems) {
    return false;
  }
  if (typeof options?.maxItems === "number" && value.length > options.maxItems) {
    return false;
  }
  const maxItemLength = options?.maxItemLength;
  return value.every(
    (item) =>
      typeof item === "string" &&
      (typeof maxItemLength !== "number" || item.length <= maxItemLength)
  );
}

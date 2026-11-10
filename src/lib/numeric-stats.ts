/**
 * Strict Numeric Parser for Character Combat Stats and Equipment Ratings.
 * TASK-P1-12 Step 1.12B — Finding B14-F04
 *
 * Requirements:
 * - Accepts valid comma-grouped numbers: "12,345", "1,234.56", 12345, 1234.56.
 * - Preserves legitimate zero values (0, "0", "0.0", "0%").
 * - Preserves supported negative numbers and decimals where semantics allow.
 * - Validates percentage formatting according to field semantics.
 * - Rejects malformed grouping: "12,34,5", "1,23,456".
 * - Rejects trailing garbage: "100px", "50abc".
 * - Rejects NaN, Infinity, -Infinity.
 * - Distinguishes missing optional values (undefined, null, "") from malformed inputs.
 * - Enforces minimum and maximum field bounds.
 */

export interface NumericParseOptions {
  allowNegative?: boolean;
  allowDecimal?: boolean;
  isPercentage?: boolean;
  min?: number;
  max?: number;
  fieldName?: string;
}

export interface NumericParseResult {
  ok: boolean;
  value?: number;
  isMissing?: boolean;
  error?: string;
}

// Regex for strictly valid standard or comma-grouped numbers
const STRICT_INTEGER_REGEX = /^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)$/;
const STRICT_DECIMAL_REGEX = /^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d+$/;

/**
 * Validates and strictly parses a user-submitted numeric stat value.
 */
export function parseStrictNumeric(val: unknown, options: NumericParseOptions = {}): NumericParseResult {
  const {
    allowNegative = false,
    allowDecimal = true,
    isPercentage = false,
    min,
    max,
    fieldName = "Field"
  } = options;

  // 1. Check for missing optional value
  if (val === undefined || val === null || val === "") {
    return { ok: true, isMissing: true, value: undefined };
  }

  let num: number;

  if (typeof val === "number") {
    if (!Number.isFinite(val) || Number.isNaN(val)) {
      return { ok: false, isMissing: false, error: `${fieldName} must be a finite number.` };
    }
    num = val;
  } else if (typeof val === "string") {
    let clean = val.trim();

    if (!clean) {
      return { ok: true, isMissing: true, value: undefined };
    }

    // Check percentage sign
    if (clean.endsWith("%")) {
      clean = clean.slice(0, -1).trim();
    } else if (clean.includes("%")) {
      return { ok: false, isMissing: false, error: `${fieldName} contains a malformed percentage.` };
    }

    // Check for negative sign
    if (clean.startsWith("-") && !allowNegative) {
      return { ok: false, isMissing: false, error: `${fieldName} does not allow negative values.` };
    }

    // Check for malformed comma grouping or trailing characters
    const isInteger = STRICT_INTEGER_REGEX.test(clean);
    const isDecimal = allowDecimal && STRICT_DECIMAL_REGEX.test(clean);

    if (!isInteger && !isDecimal) {
      return {
        ok: false,
        isMissing: false,
        error: `${fieldName} contains an invalid number format (e.g. malformed commas, trailing text, or unsupported characters).`
      };
    }

    // Strip formatting commas for evaluation
    const plainString = clean.replace(/,/g, "");
    num = Number(plainString);

    if (!Number.isFinite(num) || Number.isNaN(num)) {
      return { ok: false, isMissing: false, error: `${fieldName} could not be evaluated to a finite number.` };
    }
  } else {
    return { ok: false, isMissing: false, error: `${fieldName} must be a number or formatted string.` };
  }

  // Check integer constraint if decimals are disallowed
  if (!allowDecimal && !Number.isInteger(num)) {
    return { ok: false, isMissing: false, error: `${fieldName} must be an integer.` };
  }

  // Check negative constraint
  if (!allowNegative && num < 0) {
    return { ok: false, isMissing: false, error: `${fieldName} cannot be negative.` };
  }

  // Check bounds
  if (min !== undefined && num < min) {
    return { ok: false, isMissing: false, error: `${fieldName} cannot be less than ${min}.` };
  }
  if (max !== undefined && num > max) {
    return { ok: false, isMissing: false, error: `${fieldName} cannot exceed ${max}.` };
  }

  return { ok: true, isMissing: false, value: num };
}

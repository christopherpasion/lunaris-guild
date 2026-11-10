import { describe, it, expect } from "vitest";
import * as fs from "fs";
import * as path from "path";

describe("Gemini Model Upgrade - Verification of Sole Model gemini-3.5-flash-lite", () => {
  it("verifies app/api/member/stats/scan/route.ts targets exclusively gemini-3.5-flash-lite with zero fallback aliases", () => {
    const filePath = path.resolve(process.cwd(), "app/api/member/stats/scan/route.ts");
    const source = fs.readFileSync(filePath, "utf-8");

    // 1. Preferred sole model must be gemini-3.5-flash-lite
    expect(source).toContain('"gemini-3.5-flash-lite"');

    // 2. Retired models must be completely absent
    expect(source).not.toContain('"gemini-1.5-flash"');
    expect(source).not.toContain('"gemini-2.0-flash"');
    expect(source).not.toContain('"gemini-2.5-flash-lite"');

    // 3. Fallback aliases must also be removed per Phase 5 directive
    expect(source).not.toContain('"gemini-flash-lite-latest"');
    expect(source).not.toContain('"gemini-flash-latest"');
  });

  it("verifies services/ai_vision.py targets exclusively gemini-3.5-flash-lite with zero fallback aliases", () => {
    const filePath = path.resolve(process.cwd(), "services/ai_vision.py");
    const source = fs.readFileSync(filePath, "utf-8");

    expect(source).toContain('"gemini-3.5-flash-lite"');
    expect(source).not.toContain('"gemini-flash-lite-latest"');
    expect(source).not.toContain('"gemini-flash-latest"');
    expect(source).not.toContain('"gemini-1.5-flash"');
    expect(source).not.toContain('"gemini-2.0-flash"');
  });

  it("verifies services/attendance_ocr.py targets exclusively gemini-3.5-flash-lite with zero fallback aliases", () => {
    const filePath = path.resolve(process.cwd(), "services/attendance_ocr.py");
    const source = fs.readFileSync(filePath, "utf-8");

    expect(source).toContain('"gemini-3.5-flash-lite"');
    expect(source).not.toContain('"gemini-flash-lite-latest"');
    expect(source).not.toContain('"gemini-flash-latest"');
    expect(source).not.toContain('"gemini-1.5-flash"');
    expect(source).not.toContain('"gemini-2.0-flash"');
  });

  it("verifies services/loa_parser.py targets exclusively gemini-3.5-flash-lite with zero fallback aliases", () => {
    const filePath = path.resolve(process.cwd(), "services/loa_parser.py");
    const source = fs.readFileSync(filePath, "utf-8");

    expect(source).toContain('"gemini-3.5-flash-lite"');
    expect(source).not.toContain('"gemini-flash-lite-latest"');
    expect(source).not.toContain('"gemini-flash-latest"');
    expect(source).not.toContain('"gemini-1.5-flash"');
    expect(source).not.toContain('"gemini-2.0-flash"');
  });
});

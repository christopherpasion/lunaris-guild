import { describe, it, expect } from "vitest";
import { scrubSensitiveObject } from "@/instrumentation-client";

describe("Sentry Telemetry Scrubber & Circular Reference Protection", () => {
  it("scrubs sensitive keys (password, token, otp, secret, client_ip) from objects", () => {
    const payload = {
      user: {
        name: "TestUser",
        password: "super_secret_password",
        token: "jwt_token_here",
        client_ip: "192.168.1.100",
        nested: {
          otp: "123456",
          normalField: "allowed"
        }
      }
    };

    const cleaned = scrubSensitiveObject(payload);
    expect(cleaned.user.name).toBe("TestUser");
    expect(cleaned.user.password).toBe("[REDACTED]");
    expect(cleaned.user.token).toBe("[REDACTED]");
    expect(cleaned.user.client_ip).toBe("[REDACTED]");
    expect(cleaned.user.nested.otp).toBe("[REDACTED]");
    expect(cleaned.user.nested.normalField).toBe("allowed");
  });

  it("safely handles circular references without throwing Maximum call stack size exceeded", () => {
    const circularObj: any = {
      name: "nodeSocket",
      error: "connection_reset"
    };
    circularObj.self = circularObj;
    circularObj.nested = {
      parent: circularObj
    };

    expect(() => {
      const result = scrubSensitiveObject(circularObj);
      expect(result.name).toBe("nodeSocket");
      expect(result.self).toBe("[CIRCULAR]");
      expect(result.nested.parent).toBe("[CIRCULAR]");
    }).not.toThrow();
  });

  it("bounds recursion depth to prevent deeply nested payload exhaustion", () => {
    let deep: any = { level: 0 };
    let current = deep;
    for (let i = 1; i <= 10; i++) {
      current.child = { level: i };
      current = current.child;
    }

    const result = scrubSensitiveObject(deep);
    expect(result.level).toBe(0);
    // Deepest levels should be capped with [DEPTH_LIMIT]
    let walker = result;
    let depth = 0;
    while (walker && typeof walker.child === "object") {
      walker = walker.child;
      depth++;
    }
    expect(depth).toBeLessThanOrEqual(7);
  });
});

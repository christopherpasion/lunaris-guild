import { createSignedOAuthState, verifySignedOAuthState } from "../src/lib/auth";

function runTests() {
  console.log("=== Testing HMAC-SHA256 Stateless OAuth State ===");

  const redirectUri = "https://lunaris-olive.vercel.app/api/auth/discord/callback";
  
  // 1. Create signed state
  const state = createSignedOAuthState(redirectUri);
  console.log("Generated State:", state);
  if (!state.includes(".")) {
    throw new Error("State must be in format payload.signature");
  }

  // 2. Verify legitimate state
  const res = verifySignedOAuthState(state);
  console.log("Verification Result:", res);
  if (!res.valid || res.redirectUri !== redirectUri) {
    throw new Error("Legitimate state failed verification!");
  }

  // 3. Test tampered signature
  const tamperedState = state + "tampered";
  const tamperedRes = verifySignedOAuthState(tamperedState);
  console.log("Tampered Result:", tamperedRes);
  if (tamperedRes.valid) {
    throw new Error("Tampered state should have been rejected!");
  }

  // 4. Test malformed state
  const malformedRes = verifySignedOAuthState("notastate");
  console.log("Malformed Result:", malformedRes);
  if (malformedRes.valid) {
    throw new Error("Malformed state should have been rejected!");
  }

  console.log("✅ All OAuth state signing & verification tests passed cleanly!");
}

runTests();

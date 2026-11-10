#!/usr/bin/env node
/**
 * scripts/start_staging_web.mjs
 * =============================
 * Explicit staging web launcher.
 * Preloads .env.staging into process.env before invoking Next.js CLI.
 * Ensures normal development and production builds never load .env.staging.
 */

import fs from "fs";
import path from "path";
import dotenv from "dotenv";

const envPath = path.resolve(process.cwd(), ".env.staging");
if (!fs.existsSync(envPath)) {
  console.error("❌ Fatal Error: .env.staging not found. Staging website cannot start.");
  process.exit(1);
}

// Explicitly populate process.env from .env.staging
dotenv.config({ path: envPath, override: true });

// Ensure staging environment flags are strictly active
if (process.env.ENVIRONMENT !== "staging" && process.env.APP_ENV !== "staging") {
  console.error("❌ Fatal Error: .env.staging does not declare ENVIRONMENT=staging or APP_ENV=staging.");
  process.exit(1);
}

// Prepare arguments for Next.js CLI
const userArgs = process.argv.slice(2);
const defaultArgs = ["dev", "--port", "3000"];
const finalArgs = userArgs.length > 0 ? userArgs : defaultArgs;

process.argv = [
  process.argv[0],
  path.resolve(process.cwd(), "node_modules/next/dist/bin/next"),
  ...finalArgs
];

// Launch Next.js CLI
await import("next/dist/bin/next");

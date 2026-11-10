-- =============================================================================
-- Migration 13a: Extend attendance_status enum with 'Undecided'
-- Task: TASK-P1-13 — Step 1.13B (Finding B20-F01)
-- =============================================================================
-- In PostgreSQL, ALTER TYPE ... ADD VALUE must be committed before the new enum
-- value can be used in expressions, casts (::public.attendance_status), or
-- stored procedures (preventing error 55P04).
-- This migration runs in its own transaction block and commits before any
-- dependent RPC function (Migration 13b) is compiled or executed.
-- Idempotent: uses IF NOT EXISTS to support re-runs safely.
-- =============================================================================

ALTER TYPE public.attendance_status ADD VALUE IF NOT EXISTS 'Undecided';

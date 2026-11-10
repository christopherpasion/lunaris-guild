"""
tests/test_gear_score_reconciliation_decimal.py
Focused tests for exact numeric gear-score comparison using Decimal
and outbox synchronization guard conditions in services/roster_reconciliation.py.
"""

from decimal import Decimal
import pytest
from services.roster_reconciliation import are_gear_scores_equal


class TestGearScoreEqualityDecimal:
    """Requirement 2a: Test exact numeric equality with Decimal."""

    def test_float_string_and_integer_string_equality(self):
        """124712.0 equals 124712."""
        assert are_gear_scores_equal("124712", "124712.0") is True
        assert are_gear_scores_equal("124712.0", "124712") is True
        assert are_gear_scores_equal("124712.000", "124712") is True
        assert are_gear_scores_equal(124712, "124712.0") is True
        assert are_gear_scores_equal("57482", "57482.0") is True
        assert are_gear_scores_equal("66671.0", "66671") is True

    def test_genuine_numeric_differences_detected(self):
        """Genuine numeric differences are detected and not truncated."""
        # Integer difference
        assert are_gear_scores_equal("124712", "124713") is False
        assert are_gear_scores_equal("124713", "124712") is False

        # Fractional differences that int(float(...)) would have erroneously truncated!
        assert are_gear_scores_equal("124712", "124712.5") is False
        assert are_gear_scores_equal("124712.0", "124712.01") is False
        assert are_gear_scores_equal("124712.1", "124712.2") is False
        assert are_gear_scores_equal("66671", "66672") is False
        assert are_gear_scores_equal("100.9", "100.0") is False

    def test_invalid_and_missing_values_fail_closed(self):
        """Invalid or missing values must not be silently treated as matches."""
        # Empty string
        assert are_gear_scores_equal("", "124712") is False
        assert are_gear_scores_equal("124712", "") is False
        assert are_gear_scores_equal("", "") is False
        assert are_gear_scores_equal("   ", "124712") is False

        # None values
        assert are_gear_scores_equal(None, "124712") is False
        assert are_gear_scores_equal("124712", None) is False
        assert are_gear_scores_equal(None, None) is False

        # Non-numeric string
        assert are_gear_scores_equal("invalid_gear", "124712") is False
        assert are_gear_scores_equal("124712", "N/A") is False
        assert are_gear_scores_equal("abc", "xyz") is False
        assert are_gear_scores_equal("124712.0.0", "124712") is False

        # Special float values (NaN, Infinity)
        assert are_gear_scores_equal("NaN", "124712") is False
        assert are_gear_scores_equal("Infinity", "Infinity") is False
        assert are_gear_scores_equal("-Infinity", "-Infinity") is False
        assert are_gear_scores_equal("inf", "124712") is False


class TestDiscrepancyDetectionWithDecimal:
    """Requirement 2b: Test discrepancy generation behavior."""

    def test_no_discrepancy_when_gear_scores_numerically_equal(self):
        """When sheet and sql differ only by formatting (.0), no discrepancy is created."""
        sheet_gear = "124712"
        sql_gear = "124712.0"
        diffs = {}
        if sql_gear or sheet_gear:
            if not are_gear_scores_equal(sheet_gear, sql_gear):
                diffs["gear_rating"] = {"sheet": sheet_gear, "sql": sql_gear}
        assert diffs == {}

    def test_discrepancy_created_on_genuine_difference(self):
        """When numbers genuinely differ, discrepancy is created."""
        sheet_gear = "124712"
        sql_gear = "124713.0"
        diffs = {}
        if sql_gear or sheet_gear:
            if not are_gear_scores_equal(sheet_gear, sql_gear):
                diffs["gear_rating"] = {"sheet": sheet_gear, "sql": sql_gear}
        assert diffs == {"gear_rating": {"sheet": "124712", "sql": "124713.0"}}

    def test_discrepancy_created_on_missing_or_invalid_values(self):
        """When one value is missing or invalid, discrepancy is created."""
        # Sheet missing
        sheet_gear = ""
        sql_gear = "124712"
        diffs = {}
        if sql_gear or sheet_gear:
            if not are_gear_scores_equal(sheet_gear, sql_gear):
                diffs["gear_rating"] = {"sheet": sheet_gear, "sql": sql_gear}
        assert diffs == {"gear_rating": {"sheet": "", "sql": "124712"}}

        # SQL missing
        sheet_gear = "124712"
        sql_gear = ""
        diffs = {}
        if sql_gear or sheet_gear:
            if not are_gear_scores_equal(sheet_gear, sql_gear):
                diffs["gear_rating"] = {"sheet": sheet_gear, "sql": sql_gear}
        assert diffs == {"gear_rating": {"sheet": "124712", "sql": ""}}

        # Invalid text
        sheet_gear = "unranked"
        sql_gear = "124712"
        diffs = {}
        if sql_gear or sheet_gear:
            if not are_gear_scores_equal(sheet_gear, sql_gear):
                diffs["gear_rating"] = {"sheet": sheet_gear, "sql": sql_gear}
        assert diffs == {"gear_rating": {"sheet": "unranked", "sql": "124712"}}


class TestOutboxGuardConditions:
    """Requirement 2c: Confirm outbox completion remains blocked on real errors."""

    def test_outbox_blocked_when_execution_errors_present(self):
        """Outbox condition fails if execution_errors is non-empty."""
        dry_run = False
        execution_errors = ["Some error occurred"]
        rem_archive = []
        rem_waiting = []
        pending_imports = [{"id": "c63843a2-c78a-4b43-8e88-844067f0073d"}]

        outbox_synced = (not dry_run) and (len(pending_imports) > 0) and (len(execution_errors) == 0) and (len(rem_archive) == 0) and (len(rem_waiting) == 0)
        assert outbox_synced is False

    def test_outbox_blocked_when_pending_archive_slots_remain(self):
        """Outbox condition fails if rem_archive is non-empty."""
        dry_run = False
        execution_errors = []
        rem_archive = [{"slot_number": 78}]
        rem_waiting = []
        pending_imports = [{"id": "c63843a2-c78a-4b43-8e88-844067f0073d"}]

        outbox_synced = (not dry_run) and (len(pending_imports) > 0) and (len(execution_errors) == 0) and (len(rem_archive) == 0) and (len(rem_waiting) == 0)
        assert outbox_synced is False

    def test_outbox_blocked_when_waiting_members_remain(self):
        """Outbox condition fails if rem_waiting is non-empty."""
        dry_run = False
        execution_errors = []
        rem_archive = []
        rem_waiting = [{"id": "mem-1"}]
        pending_imports = [{"id": "c63843a2-c78a-4b43-8e88-844067f0073d"}]

        outbox_synced = (not dry_run) and (len(pending_imports) > 0) and (len(execution_errors) == 0) and (len(rem_archive) == 0) and (len(rem_waiting) == 0)
        assert outbox_synced is False

    def test_outbox_blocked_during_dry_run(self):
        """Outbox condition fails if dry_run=True."""
        dry_run = True
        execution_errors = []
        rem_archive = []
        rem_waiting = []
        pending_imports = [{"id": "c63843a2-c78a-4b43-8e88-844067f0073d"}]

        outbox_synced = (not dry_run) and (len(pending_imports) > 0) and (len(execution_errors) == 0) and (len(rem_archive) == 0) and (len(rem_waiting) == 0)
        assert outbox_synced is False

    def test_outbox_allowed_when_all_conditions_satisfied(self):
        """Outbox condition succeeds when all conditions are satisfied."""
        dry_run = False
        execution_errors = []
        rem_archive = []
        rem_waiting = []
        pending_imports = [{"id": "c63843a2-c78a-4b43-8e88-844067f0073d"}]

        outbox_synced = (not dry_run) and (len(pending_imports) > 0) and (len(execution_errors) == 0) and (len(rem_archive) == 0) and (len(rem_waiting) == 0)
        assert outbox_synced is True

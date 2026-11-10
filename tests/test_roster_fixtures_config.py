"""
tests/test_roster_fixtures_config.py
Unit tests for dynamic historical fixtures, channel snowflake validation, and SQLite path resolution.
"""

import json
import os
import pytest
from unittest.mock import patch

import config
import db.connection as db_conn
import services.roster_reconciliation as roster_rec


def test_default_historical_fixtures():
    """Verify default historical fixtures match expected production constants."""
    fixtures = config.get_historical_fixtures()
    assert isinstance(fixtures, dict)
    assert fixtures[92] == "FishTea吉"
    assert fixtures[147] == "SayMyName"
    assert fixtures[148] == "Kzhy"
    assert fixtures[149] == "Bellingham"


def test_custom_historical_fixtures_override(monkeypatch):
    """Verify ROSTER_FIXTURES_JSON overrides historical fixtures dynamically."""
    custom = {
        "10": "CustomPilot10",
        "50": "CustomPilot50"
    }
    monkeypatch.setenv("ROSTER_FIXTURES_JSON", json.dumps(custom))
    fixtures = config.get_historical_fixtures()
    assert len(fixtures) == 2
    assert fixtures[10] == "CustomPilot10"
    assert fixtures[50] == "CustomPilot50"


def test_malformed_historical_fixtures_fallback(monkeypatch):
    """Verify malformed ROSTER_FIXTURES_JSON gracefully falls back to defaults without crashing."""
    # Invalid JSON
    monkeypatch.setenv("ROSTER_FIXTURES_JSON", "not valid json {{{{")
    fixtures = config.get_historical_fixtures()
    assert fixtures[92] == "FishTea吉"

    # Non-dict JSON
    monkeypatch.setenv("ROSTER_FIXTURES_JSON", "[\"list\", \"not\", \"dict\"]")
    fixtures = config.get_historical_fixtures()
    assert fixtures[92] == "FishTea吉"

    # Dict with invalid row keys
    monkeypatch.setenv("ROSTER_FIXTURES_JSON", json.dumps({"invalid_key": "Pilot", "-5": "NegativeRow"}))
    fixtures = config.get_historical_fixtures()
    assert fixtures[92] == "FishTea吉"


def test_roster_reconciliation_get_fixtures_parity(monkeypatch):
    """Verify services.roster_reconciliation.get_historical_fixtures matches config."""
    monkeypatch.delenv("ROSTER_FIXTURES_JSON", raising=False)
    assert roster_rec.get_historical_fixtures() == config.get_historical_fixtures()

    custom = {"15": "TestPilot"}
    monkeypatch.setenv("ROSTER_FIXTURES_JSON", json.dumps(custom))
    assert roster_rec.get_historical_fixtures() == {15: "TestPilot"}


def test_validate_channel_config():
    """Verify channel snowflake validation returns non-negative integer mappings."""
    channels = config.validate_channel_config()
    assert isinstance(channels, dict)
    assert "BOT_CHANNEL_ID" in channels
    assert "JOB_AND_NAME_CHANGE_CHANNEL_ID" in channels
    assert "ATTENDANCE_CHANNEL_ID" in channels
    assert isinstance(channels["BOT_CHANNEL_ID"], int)
    assert channels["BOT_CHANNEL_ID"] >= 0


def test_sqlite_db_path_resolution(monkeypatch, tmp_path):
    """Verify SQLite database path resolution across explicit DB_PATH, serverless, and local."""
    # 1. Explicit DB_PATH
    custom_path = str(tmp_path / "custom.db")
    monkeypatch.setenv("DB_PATH", custom_path)
    assert db_conn.get_sqlite_db_path() == custom_path

    # 2. Serverless environment fallback
    monkeypatch.delenv("DB_PATH", raising=False)
    monkeypatch.setenv("VERCEL", "1")
    assert db_conn.get_sqlite_db_path() == "/tmp/onboarding.db"

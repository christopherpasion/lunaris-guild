from concurrent.futures import ThreadPoolExecutor
import threading
import pytest
import database


@pytest.fixture
def isolated_auction_db(tmp_path, monkeypatch):
    import db

    db_file = tmp_path / "test_step_1_4a_auction.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    db.initialize_all_databases(raise_on_error=True)
    return db_file


def test_b03_f08_atomic_award_duplicate_race_and_pass_guard(isolated_auction_db):
    """
    B03-F08:
    - award_auction_unit_direct atomically transitions status='Pending' -> 'Awarded'
      and rotates the winner's remaining pending units for the same item.
    - Concurrent/duplicate award attempts on the same request_id allow only one caller
      to succeed; all others return None and do not re-rotate.
    - pass_auction_unit_direct only updates 'Pending' rows and returns None once awarded/cancelled.
    """
    units = [
        {
            "request_id": "9001-1-1",
            "message_id": 9001,
            "user_id": 5001,
            "ign": "AlphaWinner",
            "team": "Main",
            "category": "Card",
            "item": "Dracula Card",
            "canonical_item": "Dracula Card",
            "unit_label": "1/2",
            "qty_total": 2,
            "status": "Pending",
            "message_link": "https://discord.com/1",
            "created_at": "2026-10-01 10:00:00",
            "sheet_synced": 1,
        },
        {
            "request_id": "9001-1-2",
            "message_id": 9001,
            "user_id": 5001,
            "ign": "AlphaWinner",
            "team": "Main",
            "category": "Card",
            "item": "Dracula Card",
            "canonical_item": "Dracula Card",
            "unit_label": "2/2",
            "qty_total": 2,
            "status": "Pending",
            "message_link": "https://discord.com/1",
            "created_at": "2026-10-01 10:00:00",
            "sheet_synced": 1,
        },
        {
            "request_id": "9002-1-1",
            "message_id": 9002,
            "user_id": 5002,
            "ign": "BravoWaiting",
            "team": "Main",
            "category": "Card",
            "item": "Dracula Card",
            "canonical_item": "Dracula Card",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/2",
            "created_at": "2026-10-01 10:05:00",
            "sheet_synced": 1,
        },
    ]
    database.save_auction_request_units(units)

    barrier = threading.Barrier(4)

    def _try_award(_idx: int):
        barrier.wait()
        return database.award_auction_unit_direct("9001-1-1")

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_try_award, range(4)))

    successes = [r for r in results if r is not None]
    assert len(successes) == 1
    assert successes[0]["request_id"] == "9001-1-1"
    assert successes[0]["status"] == "Awarded"
    assert successes[0]["sheet_synced"] == 0

    # Remaining unit 2/2 for AlphaWinner was rotated behind BravoWaiting
    unit2 = database.get_auction_request_by_id("9001-1-2")
    bravo = database.get_auction_request_by_id("9002-1-1")
    assert unit2["status"] == "Pending"
    assert unit2["created_at"] > bravo["created_at"]
    assert unit2["sheet_synced"] == 0

    # Passing on an already-Awarded unit must return None
    assert database.pass_auction_unit_direct("9001-1-1") is None

    # Passing on Bravo's pending unit moves Bravo behind Alpha's rotated unit
    passed_bravo = database.pass_auction_unit_direct("9002-1-1")
    assert passed_bravo is not None
    assert passed_bravo["status"] == "Pending"
    assert passed_bravo["sheet_synced"] == 0


def test_b03_f09_atomic_edit_replacement_and_awarded_unit_protection(isolated_auction_db):
    """
    B03-F09:
    - save_auction_request_units never overwrites an 'Awarded' unit back to 'Pending'.
    - replace_auction_requests_for_message executes DELETE + INSERT in a single transaction
      so an error during insertion rolls back the deletion and preserves existing pending rows.
    """
    msg_id = 9100
    initial_units = [
        {
            "request_id": f"{msg_id}-1-1",
            "message_id": msg_id,
            "user_id": 6001,
            "ign": "EditTester",
            "team": "Main",
            "category": "Gear",
            "item": "Lvl 90 Royal Bow",
            "canonical_item": "Lvl 90 Royal Bow",
            "unit_label": "1/2",
            "qty_total": 2,
            "status": "Awarded",
            "message_link": "https://discord.com/edit1",
            "created_at": "2026-10-02 10:00:00",
            "sheet_synced": 1,
        },
        {
            "request_id": f"{msg_id}-1-2",
            "message_id": msg_id,
            "user_id": 6001,
            "ign": "EditTester",
            "team": "Main",
            "category": "Gear",
            "item": "Lvl 90 Royal Bow",
            "canonical_item": "Lvl 90 Royal Bow",
            "unit_label": "2/2",
            "qty_total": 2,
            "status": "Pending",
            "message_link": "https://discord.com/edit1",
            "created_at": "2026-10-02 10:00:00",
            "sheet_synced": 1,
        },
    ]
    database.save_auction_request_units(initial_units)

    # 1. Attempting to re-save unit 1-1 with status='Pending' must NOT overwrite the Awarded row
    overwrite_attempt = [
        {
            **initial_units[0],
            "status": "Pending",
            "item": "Tampered Item",
        }
    ]
    database.save_auction_request_units(overwrite_attempt)
    u1 = database.get_auction_request_by_id(f"{msg_id}-1-1")
    assert u1["status"] == "Awarded"
    assert u1["item"] == "Lvl 90 Royal Bow"

    # 2. Malformed new_units during replace_auction_requests_for_message must roll back the DELETE
    malformed_units = [{"request_id": f"{msg_id}-2-1"}]  # missing required keys -> KeyError inside transaction
    with pytest.raises(KeyError):
        database.replace_auction_requests_for_message(msg_id, malformed_units)

    # Both the Awarded unit and the Pending unit must still exist intact
    remaining = database.get_auction_requests_by_message_id(msg_id)
    assert len(remaining) == 2
    assert {r["request_id"]: r["status"] for r in remaining} == {
        f"{msg_id}-1-1": "Awarded",
        f"{msg_id}-1-2": "Pending",
    }


def test_b03_f10_conditional_sync_ack_and_canonical_update_dirty_flag(isolated_auction_db):
    """
    B03-F10:
    - mark_auction_requests_synced with snapshot updated_at only marks rows whose updated_at
      matches the snapshot, preventing stale sync acks from hiding concurrent edits/awards.
    - update_auction_request_canonical_item and update_auction_request_item bump updated_at
      and set sheet_synced = 0.
    """
    units = [
        {
            "request_id": "9200-1-1",
            "message_id": 9200,
            "user_id": 7001,
            "ign": "SyncUserA",
            "team": "Main",
            "category": "Relic",
            "item": "Aegis",
            "canonical_item": "Aegis",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/s1",
            "created_at": "2026-10-03 10:00:00",
            "updated_at": "2026-10-03 10:00:00",
            "sheet_synced": 0,
        },
        {
            "request_id": "9200-1-2",
            "message_id": 9200,
            "user_id": 7001,
            "ign": "SyncUserA",
            "team": "Main",
            "category": "Relic",
            "item": "Star Core",
            "canonical_item": "Star Core",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/s1",
            "created_at": "2026-10-03 10:00:00",
            "updated_at": "2026-10-03 10:00:00",
            "sheet_synced": 0,
        },
    ]
    database.save_auction_request_units(units)
    snapshot = database.get_unsynced_auction_requests()
    assert len(snapshot) == 2

    # Simulate a concurrent edit/canonical update on 9200-1-2 while sheet sync is in flight
    database.execute_query(
        "UPDATE auction_requests SET status = 'Cancelled', updated_at = '2099-01-01 00:00:00', sheet_synced = 0 WHERE request_id = '9200-1-2'",
        commit=True,
    )

    # Acknowledge sync using the pre-flight snapshot
    synced_count = database.mark_auction_requests_synced(snapshot)
    assert synced_count == 1

    r1 = database.get_auction_request_by_id("9200-1-1")
    r2 = database.get_auction_request_by_id("9200-1-2")
    assert r1["sheet_synced"] == 1
    assert r2["sheet_synced"] == 0  # Stale sync ack rejected because updated_at changed!

    # Updating canonical_item or item must reset sheet_synced = 0
    database.update_auction_request_canonical_item("9200-1-1", "Luminous Aegis: Divine")
    r1_after_canon = database.get_auction_request_by_id("9200-1-1")
    assert r1_after_canon["canonical_item"] == "Luminous Aegis: Divine"
    assert r1_after_canon["sheet_synced"] == 0

    database.mark_auction_requests_synced(["9200-1-1"])
    assert database.get_auction_request_by_id("9200-1-1")["sheet_synced"] == 1

    database.update_auction_request_item("9200-1-1", "Divine Aegis", "Luminous Aegis: Divine", category="Relic")
    r1_after_item = database.get_auction_request_by_id("9200-1-1")
    assert r1_after_item["item"] == "Divine Aegis"
    assert r1_after_item["sheet_synced"] == 0


def test_b03_f11_web_bidder_identity_isolation_on_award_next_and_cancel(isolated_auction_db):
    """
    B03-F11:
    - Unlinked web bidders (user_id=0, message_id=0) are isolated by IGN:
      1. Awarding WebBidderA's unit 1/2 rotates ONLY WebBidderA's unit 2/2 and does NOT rotate WebBidderB's unit!
      2. get_next_in_line with exclude_user_id=0 and exclude_ign='WebBidderA' returns WebBidderB.
      3. cancel_single_auction_item with user_id=0 and ign='WebBidderA' cancels ONLY WebBidderA's units.
    - Linked web bidders automatically resolve their Discord user_id from member_profiles / applications.
    """
    database.execute_query(
        "INSERT INTO member_profiles (user_id, ign, updated_at) VALUES (?, ?, ?)",
        (88001, "LinkedWebPilot", "2026-10-04 08:00:00"),
        commit=True,
    )

    inserted = database.insert_web_auction_requests_if_missing([
        {
            "request_id": "web-alpha-1",
            "ign": "WebBidderA",
            "category": "Card",
            "item": "Ghostring Card",
            "canonical_item": "Ghostring Card",
            "unit_label": "1/2",
            "status": "Pending",
            "created_at": "2026-10-04 09:00:00",
        },
        {
            "request_id": "web-alpha-2",
            "ign": "WebBidderA",
            "category": "Card",
            "item": "Ghostring Card",
            "canonical_item": "Ghostring Card",
            "unit_label": "2/2",
            "status": "Pending",
            "created_at": "2026-10-04 09:00:00",
        },
        {
            "request_id": "web-bravo-1",
            "ign": "WebBidderB",
            "category": "Card",
            "item": "Ghostring Card",
            "canonical_item": "Ghostring Card",
            "unit_label": "1/1",
            "status": "Pending",
            "created_at": "2026-10-04 09:05:00",
        },
        {
            "request_id": "web-linked-1",
            "ign": "LinkedWebPilot",
            "category": "Card",
            "item": "Ghostring Card",
            "canonical_item": "Ghostring Card",
            "unit_label": "1/1",
            "status": "Pending",
            "created_at": "2026-10-04 09:10:00",
        },
    ])
    assert inserted == 4

    # LinkedWebPilot resolved user_id = 88001 from member_profiles
    linked_rec = database.get_auction_request_by_id("web-linked-1")
    assert linked_rec["user_id"] == 88001

    # Award WebBidderA's first unit (user_id == 0)
    awarded = database.award_auction_unit_direct("web-alpha-1")
    assert awarded is not None
    assert awarded["status"] == "Awarded"

    # WebBidderA's second unit was rotated, while WebBidderB's unit timestamp was NOT touched!
    alpha_2 = database.get_auction_request_by_id("web-alpha-2")
    bravo_1 = database.get_auction_request_by_id("web-bravo-1")
    assert bravo_1["created_at"] == "2026-10-04 09:05:00"
    assert alpha_2["created_at"] > bravo_1["created_at"]

    # Next in line excluding WebBidderA (user_id=0, exclude_ign='WebBidderA') must return WebBidderB
    next_bidder = database.get_next_in_line(
        "Ghostring Card",
        exclude_user_id=0,
        exclude_ign="WebBidderA",
    )
    assert next_bidder is not None
    assert next_bidder["ign"] == "WebBidderB"

    # Cancelling WebBidderA's remaining unit must NOT cancel WebBidderB's unit
    cancelled_cnt = database.cancel_single_auction_item(
        0,
        "Ghostring Card",
        0,
        ign="WebBidderA",
    )
    assert cancelled_cnt == 1
    assert database.get_auction_request_by_id("web-alpha-2")["status"] == "Cancelled"
    assert database.get_auction_request_by_id("web-bravo-1")["status"] == "Pending"


def test_b03_f12_flush_inactive_bids_with_historical_applications(isolated_auction_db):
    """
    B03-F12:
    - A member with an older historical application (stale IGN) and a newer approved application
      (active IGN) must NOT have their pending auction bids cancelled during flush_inactive_auction_bids.
    - Instead, their pending bid is auto-renamed to their active IGN atomically.
    """
    uid = 99001
    # Insert an older application with a stale IGN and a newer approved application with an active IGN
    database.execute_query(
        "INSERT INTO applications (user_id, username, ticket_channel_id, status, ign, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (uid, "user99001", 1001, "approved", "StaleHistoricalIgn", "2026-01-01 00:00:00"),
        commit=True,
    )
    database.execute_query(
        "INSERT INTO applications (user_id, username, ticket_channel_id, status, ign, created_at, approved_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (uid, "user99001", 1002, "approved", "CurrentActiveIgn", "2026-06-01 00:00:00", "2026-06-01 01:00:00"),
        commit=True,
    )

    database.save_auction_request_units([
        {
            "request_id": "9500-1-1",
            "message_id": 9500,
            "user_id": uid,
            "ign": "StaleHistoricalIgn",
            "team": "Main",
            "category": "Gear",
            "item": "Lvl 90 Royal Bow",
            "canonical_item": "Lvl 90 Royal Bow",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/9500",
            "created_at": "2026-10-05 10:00:00",
            "sheet_synced": 1,
        }
    ])

    flushed = database.flush_inactive_auction_bids(["CurrentActiveIgn", "OtherActivePilot"])
    assert flushed == 0

    bid = database.get_auction_request_by_id("9500-1-1")
    assert bid["status"] == "Pending"
    assert bid["ign"] == "CurrentActiveIgn"
    assert bid["sheet_synced"] == 0

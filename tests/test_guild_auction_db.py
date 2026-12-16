import pytest
import database


TEST_MESSAGE_IDS = (
    999888777111, 1110001, 1110002, 1110003, 555666777, 999888777333,
    999888777444, 999888777555, 999888777666, 999888777777,
    888111001, 888111002, 888111003, 888111004, 888111005, 888111006,
    777111001, 777111002, 777111003,
    999888777441, 999888777442, 888777666001, 888777666002, 888777666003,
    91001, 91002, 92001, 92002, 93001, 93002
)


def _cleanup_test_auction_data():
    placeholders = ",".join("?" for _ in TEST_MESSAGE_IDS)
    database.execute_query(
        f"DELETE FROM auction_requests WHERE message_id IN ({placeholders})",
        TEST_MESSAGE_IDS,
        commit=True
    )


@pytest.fixture(autouse=True)
def clean_auction_table():
    database.init_auction_tables()
    _cleanup_test_auction_data()
    yield
    _cleanup_test_auction_data()



def test_auction_db_crud_and_locks():
    database.init_auction_tables()

    msg_id = 999888777111
    user_id = 1234567890
    units = [
        {
            "request_id": f"{msg_id}-1-1",
            "message_id": msg_id,
            "user_id": user_id,
            "ign": "TestHero",
            "team": "Elite",
            "category": "Card",
            "item": "Orc Hero Card",
            "unit_label": "1/2",
            "qty_total": 2,
            "status": "Pending",
            "message_link": f"https://discord.com/channels/1/2/{msg_id}",
            "sheet_synced": 0,
        },
        {
            "request_id": f"{msg_id}-1-2",
            "message_id": msg_id,
            "user_id": user_id,
            "ign": "TestHero",
            "team": "Elite",
            "category": "Card",
            "item": "Orc Hero Card",
            "unit_label": "2/2",
            "qty_total": 2,
            "status": "Pending",
            "message_link": f"https://discord.com/channels/1/2/{msg_id}",
            "sheet_synced": 0,
        },
    ]

    # Save
    res = database.save_auction_request_units(units)
    assert res is True

    # Retrieve
    records = database.get_auction_requests_by_message_id(msg_id)
    assert len(records) == 2
    assert records[0]["item"] == "Orc Hero Card"
    assert records[0]["status"] == "Pending"

    # Pending units count check (abuse guard)
    pending_count = database.get_pending_units_count(user_id)
    assert pending_count >= 2

    # Can edit when still pending
    can_edit, reason = database.can_edit_auction_message(msg_id)
    assert can_edit is True

    # Check unsynced
    unsynced = database.get_unsynced_auction_requests()
    assert any(u["request_id"] == f"{msg_id}-1-1" for u in unsynced)

    # Mark synced
    database.mark_auction_requests_synced([f"{msg_id}-1-1", f"{msg_id}-1-2"])
    unsynced_after = database.get_unsynced_auction_requests()
    assert not any(u["request_id"] == f"{msg_id}-1-1" for u in unsynced_after)

    # Award one unit -> edit should now be locked
    database.update_auction_request_status(f"{msg_id}-1-1", "Awarded")
    can_edit_locked, lock_reason = database.can_edit_auction_message(msg_id)
    assert can_edit_locked is False
    assert "locked" in lock_reason.lower()

    # Cancel message: Awarded unit must remain Awarded, Pending unit becomes Cancelled
    cancelled_count = database.cancel_auction_requests_by_message_id(msg_id)
    assert cancelled_count == 1  # only unit 2 was cancelled
    u1 = database.get_auction_request_by_id(f"{msg_id}-1-1")
    u2 = database.get_auction_request_by_id(f"{msg_id}-1-2")
    assert u1["status"] == "Awarded"
    assert u2["status"] == "Cancelled"

    # Clean up test rows
    database.execute_query("DELETE FROM auction_requests WHERE message_id = ?", (msg_id,), commit=True)


def test_get_pending_bidding_queue():
    database.init_auction_tables()
    m1 = 1110001
    m2 = 1110002
    units = [
        {
            "request_id": f"{m1}-1-1",
            "message_id": m1,
            "user_id": 101,
            "ign": "BiderA",
            "team": "Elite",
            "category": "Gear",
            "item": "Test Royal Orlean's Necklace lvl 90",
            "canonical_item": "Test Lvl 90 Royal Orleans Necklace",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "link1",
            "created_at": "2026-10-04 10:00:00",
            "sheet_synced": 0,
        },
        {
            "request_id": f"{m2}-1-1",
            "message_id": m2,
            "user_id": 102,
            "ign": "BiderB",
            "team": "Sub",
            "category": "Gear",
            "item": "Test Lvl 90 Royal Orlean’s Necklace",
            "canonical_item": "Test Lvl 90 Royal Orleans Necklace",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "link2",
            "created_at": "2026-10-04 10:05:00",
            "sheet_synced": 0,
        },
    ]
    database.save_auction_request_units(units)
    queue = database.get_pending_bidding_queue("Gear")

    assert "Test Lvl 90 Royal Orleans Necklace" in queue
    bidders = queue["Test Lvl 90 Royal Orleans Necklace"]
    assert len(bidders) == 2
    assert bidders[0]["ign"] == "BiderA"
    assert bidders[1]["ign"] == "BiderB"

    # Cleanup
    database.execute_query("DELETE FROM auction_requests WHERE message_id IN (?, ?)", (m1, m2), commit=True)


def test_user_active_bids_and_cancel_single():
    database.init_auction_tables()
    u_id = 777888999
    m_id = 555666777
    units = [
        {
            "request_id": f"{m_id}-1-1",
            "message_id": m_id,
            "user_id": u_id,
            "ign": "ActiveTester",
            "team": "Elite",
            "category": "Card",
            "item": "Orc Hero Card",
            "canonical_item": "Mirage: Orc Hero Card",
            "unit_label": "1/2",
            "qty_total": 2,
            "status": "Pending",
            "message_link": "https://discord.com/channels/1/2/3",
            "created_at": "2026-10-04 12:00:00",
            "sheet_synced": 0,
        },
        {
            "request_id": f"{m_id}-1-2",
            "message_id": m_id,
            "user_id": u_id,
            "ign": "ActiveTester",
            "team": "Elite",
            "category": "Card",
            "item": "Orc Hero Card",
            "canonical_item": "Mirage: Orc Hero Card",
            "unit_label": "2/2",
            "qty_total": 2,
            "status": "Pending",
            "message_link": "https://discord.com/channels/1/2/3",
            "created_at": "2026-10-04 12:00:00",
            "sheet_synced": 0,
        },
        {
            "request_id": f"{m_id}-2-1",
            "message_id": m_id,
            "user_id": u_id,
            "ign": "ActiveTester",
            "team": "Elite",
            "category": "Gear",
            "item": "Royal Bow lvl 90",
            "canonical_item": "Lvl 90 Royal Bow",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/channels/1/2/3",
            "created_at": "2026-10-04 12:00:00",
            "sheet_synced": 0,
        },
    ]
    database.save_auction_request_units(units)

    # 1. Fetch active bids
    active_bids = database.get_user_active_bids(u_id)
    assert len(active_bids) == 2  # 2 distinct items (Card with qty 2, Gear with qty 1)

    card_bid = next(b for b in active_bids if b["category"] == "Card")
    assert card_bid["display_item"] == "Mirage: Orc Hero Card"
    assert card_bid["qty"] == 2

    # 2. Check queue position
    pos, total = database.get_member_queue_position("Mirage: Orc Hero Card", "2026-10-04 12:00:00")
    assert pos >= 1
    assert total >= 1

    # 3. Cancel single item (cancels both pending units 1/2 and 2/2)
    cancelled = database.cancel_single_auction_item(m_id, "Mirage: Orc Hero Card", u_id)
    assert cancelled == 2

    # Active bids should now only have the Gear item
    active_bids_after = database.get_user_active_bids(u_id)
    assert len(active_bids_after) == 1
    assert active_bids_after[0]["display_item"] == "Lvl 90 Royal Bow"

    # Cleanup
    database.execute_query("DELETE FROM auction_requests WHERE message_id = ?", (m_id,), commit=True)


def test_sync_member_name_change_updates_auction_requests():
    """Verify that sync_member_name_change updates ign and marks sheet_synced = 0 in auction_requests."""
    database.init_auction_tables()
    m_id = 999888777333
    u_id = 777666555444

    units = [
        {
            "request_id": f"{m_id}-1-1",
            "message_id": m_id,
            "user_id": u_id,
            "ign": "OldName",
            "team": "Elite",
            "category": "Relic",
            "item": "Luminous Aegis: Divine",
            "canonical_item": "Luminous Aegis: Divine",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/channels/1/2/3",
            "created_at": "2026-10-05 12:00:00",
            "sheet_synced": 1,
        }
    ]
    database.save_auction_request_units(units)

    # Perform rename cascade
    import db.members as members_db
    members_db.sync_member_name_change(user_id=u_id, new_ign="NewName", old_ign="OldName")

    # Check auction_requests record
    rec = database.get_auction_request_by_id(f"{m_id}-1-1")
    assert rec is not None
    assert rec["ign"] == "NewName"
    assert rec["sheet_synced"] == 0

    # Cleanup
    database.execute_query("DELETE FROM auction_requests WHERE message_id = ?", (m_id,), commit=True)


def test_get_all_pending_synced_and_next_in_line():
    """Verify that get_all_pending_synced_auction_requests and get_next_in_line work correctly."""
    database.init_auction_tables()
    m_id1 = 999888777441
    m_id2 = 999888777442
    u_id1 = 111222333444
    u_id2 = 555666777888

    units = [
        {
            "request_id": f"{m_id1}-1-1",
            "message_id": m_id1,
            "user_id": u_id1,
            "ign": "PlayerOne",
            "team": "Elite",
            "category": "Relic",
            "item": "Test Luminous Aegis: Divine",
            "canonical_item": "Test Luminous Aegis: Divine",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/channels/1/2/3",
            "created_at": "2026-10-05 10:00:00",
            "sheet_synced": 1,
        },
        {
            "request_id": f"{m_id2}-1-1",
            "message_id": m_id2,
            "user_id": u_id2,
            "ign": "PlayerTwo",
            "team": "Sub",
            "category": "Relic",
            "item": "Test Luminous Aegis: Divine",
            "canonical_item": "Test Luminous Aegis: Divine",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/channels/1/2/4",
            "created_at": "2026-10-05 10:05:00",
            "sheet_synced": 1,
        },
    ]
    database.save_auction_request_units(units)

    # 1. Test get_all_pending_synced_auction_requests
    synced = database.get_all_pending_synced_auction_requests()
    synced_ids = [r["request_id"] for r in synced]
    assert f"{m_id1}-1-1" in synced_ids
    assert f"{m_id2}-1-1" in synced_ids

    # 2. Test get_next_in_line
    next1 = database.get_next_in_line("Test Luminous Aegis: Divine")
    assert next1 is not None
    assert next1["user_id"] == u_id1

    # Next excluding player 1
    next2 = database.get_next_in_line("Test Luminous Aegis: Divine", exclude_user_id=u_id1)
    assert next2 is not None
    assert next2["user_id"] == u_id2

    # Cleanup
    database.execute_query("DELETE FROM auction_requests WHERE message_id IN (?, ?)", (m_id1, m_id2), commit=True)


def test_flush_inactive_auction_bids():
    """Verify that flush_inactive_auction_bids cancels bids for players who left the active roster."""
    database.init_auction_tables()
    m_id = 999888777555
    u_id = 999111222333

    units = [
        {
            "request_id": f"{m_id}-1-1",
            "message_id": m_id,
            "user_id": u_id,
            "ign": "GhostMember",
            "team": "Elite",
            "category": "Card",
            "item": "Mirage: Mistress Card",
            "canonical_item": "Mirage: Mistress Card",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/channels/1/2/3",
            "created_at": "2026-10-05 11:00:00",
            "sheet_synced": 1,
        }
    ]
    database.save_auction_request_units(units)

    # Active list that does NOT include GhostMember
    active_roster = ["ActiveHero", "HarOO", "PawbloEscoBear"]
    flushed_count = database.flush_inactive_auction_bids(active_roster)
    assert flushed_count >= 1

    rec = database.get_auction_request_by_id(f"{m_id}-1-1")
    assert rec["status"] == "Cancelled (Left Guild)"
    assert rec["sheet_synced"] == 0

    # Cleanup
    database.execute_query("DELETE FROM auction_requests WHERE message_id = ?", (m_id,), commit=True)


def test_stealth_priority_queue_sorting():
    """Verify that members in the stealth priority list silently jump to the front of the queue."""
    database.init_auction_tables()
    m_id1 = 888777666001
    m_id2 = 888777666002
    m_id3 = 888777666003

    units = [
        {
            "request_id": f"{m_id1}-1-1",
            "message_id": m_id1,
            "user_id": 1001,
            "ign": "NormalEarly",
            "team": "Elite",
            "category": "Gear",
            "item": "Lvl 90 Royal Bow",
            "canonical_item": "Lvl 90 Royal Bow",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/channels/1/2/3",
            "created_at": "2026-10-06 10:00:00",
            "sheet_synced": 1,
        },
        {
            "request_id": f"{m_id2}-1-1",
            "message_id": m_id2,
            "user_id": 1002,
            "ign": "NormalMiddle",
            "team": "Elite",
            "category": "Gear",
            "item": "Lvl 90 Royal Bow",
            "canonical_item": "Lvl 90 Royal Bow",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/channels/1/2/3",
            "created_at": "2026-10-06 10:15:00",
            "sheet_synced": 1,
        },
        {
            "request_id": f"{m_id3}-1-1",
            "message_id": m_id3,
            "user_id": 1003,
            "ign": "StealthVIP",
            "team": "Sub",
            "category": "Gear",
            "item": "Lvl 90 Royal Bow",
            "canonical_item": "Lvl 90 Royal Bow",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/channels/1/2/3",
            "created_at": "2026-10-06 10:30:00",
            "sheet_synced": 1,
        },
    ]

    try:
        database.save_auction_request_units(units)

        # 1. Without priority: strictly FIFO
        database.set_auction_priority_list([])
        q_default = database.get_pending_bidding_queue("Gear")
        assert "Lvl 90 Royal Bow" in q_default
        bidders_default = [b["ign"] for b in q_default["Lvl 90 Royal Bow"]]
        assert bidders_default == ["NormalEarly", "NormalMiddle", "StealthVIP"]

        # 2. Add StealthVIP to priority list -> jumps silently to #1
        database.set_auction_priority_list(["StealthVIP"])
        q_prio = database.get_pending_bidding_queue("Gear")
        bidders_prio = [b["ign"] for b in q_prio["Lvl 90 Royal Bow"]]
        assert bidders_prio == ["StealthVIP", "NormalEarly", "NormalMiddle"]

        # 3. Check get_member_queue_position reflects priority accurately
        vip_pos, vip_total = database.get_member_queue_position("Lvl 90 Royal Bow", "2026-10-06 10:30:00", ign="StealthVIP")
        assert vip_pos == 1
        assert vip_total == 3

        early_pos, early_total = database.get_member_queue_position("Lvl 90 Royal Bow", "2026-10-06 10:00:00", ign="NormalEarly")
        assert early_pos == 2
        assert early_total == 3

        # 4. Check get_next_in_line picks StealthVIP
        next_winner = database.get_next_in_line("Lvl 90 Royal Bow")
        assert next_winner is not None
        assert next_winner["ign"] == "StealthVIP"

        # 5. Multiple priority members: ordered by Column P order
        database.set_auction_priority_list(["NormalMiddle", "StealthVIP"])
        q_multi = database.get_pending_bidding_queue("Gear")
        bidders_multi = [b["ign"] for b in q_multi["Lvl 90 Royal Bow"]]
        assert bidders_multi == ["NormalMiddle", "StealthVIP", "NormalEarly"]

        # 6. Clearing priority list restores natural FIFO
        database.set_auction_priority_list([])
        q_restored = database.get_pending_bidding_queue("Gear")
        bidders_restored = [b["ign"] for b in q_restored["Lvl 90 Royal Bow"]]
        assert bidders_restored == ["NormalEarly", "NormalMiddle", "StealthVIP"]

    finally:
        database.set_auction_priority_list([])
        database.execute_query(
            "DELETE FROM auction_requests WHERE message_id IN (?, ?, ?)",
            (m_id1, m_id2, m_id3),
            commit=True
        )


def test_auction_category_priority_isolation():
    database.init_auction_tables()
    m_card1, m_card2 = 91001, 91002
    m_relic1, m_relic2 = 92001, 92002
    m_gear1, m_gear2 = 93001, 93002

    units = [
        # Cards
        {
            "request_id": f"{m_card1}-1-1",
            "message_id": m_card1,
            "user_id": 201,
            "ign": "NormalCardBidder",
            "team": "Elite",
            "category": "Card",
            "item": "Dracula Card",
            "canonical_item": "Dracula Card",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/1",
            "created_at": "2026-10-06 10:00:00",
            "sheet_synced": 1,
        },
        {
            "request_id": f"{m_card2}-1-1",
            "message_id": m_card2,
            "user_id": 202,
            "ign": "VipPrioMember",
            "team": "Elite",
            "category": "Card",
            "item": "Dracula Card",
            "canonical_item": "Dracula Card",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/2",
            "created_at": "2026-10-06 10:30:00",
            "sheet_synced": 1,
        },
        # Relics
        {
            "request_id": f"{m_relic1}-1-1",
            "message_id": m_relic1,
            "user_id": 201,
            "ign": "NormalCardBidder",
            "team": "Elite",
            "category": "Relic",
            "item": "Destiny Star Core",
            "canonical_item": "Destiny Star Core",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/3",
            "created_at": "2026-10-06 10:00:00",
            "sheet_synced": 1,
        },
        {
            "request_id": f"{m_relic2}-1-1",
            "message_id": m_relic2,
            "user_id": 202,
            "ign": "VipPrioMember",
            "team": "Elite",
            "category": "Relic",
            "item": "Destiny Star Core",
            "canonical_item": "Destiny Star Core",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/4",
            "created_at": "2026-10-06 10:30:00",
            "sheet_synced": 1,
        },
        # Gear
        {
            "request_id": f"{m_gear1}-1-1",
            "message_id": m_gear1,
            "user_id": 201,
            "ign": "NormalCardBidder",
            "team": "Elite",
            "category": "Gear",
            "item": "Lvl 90 Royal Bow",
            "canonical_item": "Lvl 90 Royal Bow",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/5",
            "created_at": "2026-10-06 10:00:00",
            "sheet_synced": 1,
        },
        {
            "request_id": f"{m_gear2}-1-1",
            "message_id": m_gear2,
            "user_id": 202,
            "ign": "VipPrioMember",
            "team": "Elite",
            "category": "Gear",
            "item": "Lvl 90 Royal Bow",
            "canonical_item": "Lvl 90 Royal Bow",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/6",
            "created_at": "2026-10-06 10:30:00",
            "sheet_synced": 1,
        },
    ]

    try:
        database.save_auction_request_units(units)

        # 1. VipPrioMember only granted priority in Cards (Column P)
        database.set_auction_category_priorities({
            "Card": ["VipPrioMember"],
            "Relic": [],
            "Gear": [],
        })

        # Cards queue: VipPrioMember MUST jump to #1 ahead of earlier bidder
        q_card = database.get_pending_bidding_queue("Card")
        assert [b["ign"] for b in q_card["Dracula Card"]] == ["VipPrioMember", "NormalCardBidder"]

        # Relics queue: VipPrioMember is NOT in Relics priority -> remains strictly FIFO (#2)
        q_relic = database.get_pending_bidding_queue("Relic")
        assert [b["ign"] for b in q_relic["Destiny Star Core"]] == ["NormalCardBidder", "VipPrioMember"]

        # Gear queue: VipPrioMember is NOT in Gear priority -> remains strictly FIFO (#2)
        q_gear = database.get_pending_bidding_queue("Gear")
        assert [b["ign"] for b in q_gear["Lvl 90 Royal Bow"]] == ["NormalCardBidder", "VipPrioMember"]

        # 2. Check get_member_queue_position category isolation
        card_vip_pos, _ = database.get_member_queue_position("Dracula Card", "2026-10-06 10:30:00", ign="VipPrioMember")
        assert card_vip_pos == 1

        relic_vip_pos, _ = database.get_member_queue_position("Destiny Star Core", "2026-10-06 10:30:00", ign="VipPrioMember")
        assert relic_vip_pos == 2

        gear_vip_pos, _ = database.get_member_queue_position("Lvl 90 Royal Bow", "2026-10-06 10:30:00", ign="VipPrioMember")
        assert gear_vip_pos == 2

        # 3. Check get_next_in_line category isolation
        assert database.get_next_in_line("Dracula Card")["ign"] == "VipPrioMember"
        assert database.get_next_in_line("Destiny Star Core")["ign"] == "NormalCardBidder"
        assert database.get_next_in_line("Lvl 90 Royal Bow")["ign"] == "NormalCardBidder"

        # 4. Now give VipPrioMember priority only in Gear (Column R)
        database.set_auction_category_priorities({
            "Card": [],
            "Relic": [],
            "Gear": ["VipPrioMember"],
        })

        assert [b["ign"] for b in database.get_pending_bidding_queue("Card")["Dracula Card"]] == ["NormalCardBidder", "VipPrioMember"]
        assert [b["ign"] for b in database.get_pending_bidding_queue("Relic")["Destiny Star Core"]] == ["NormalCardBidder", "VipPrioMember"]
        assert [b["ign"] for b in database.get_pending_bidding_queue("Gear")["Lvl 90 Royal Bow"]] == ["VipPrioMember", "NormalCardBidder"]

    finally:
        database.set_auction_category_priorities({"Card": [], "Relic": [], "Gear": []})
        database.execute_query(
            "DELETE FROM auction_requests WHERE message_id IN (?, ?, ?, ?, ?, ?)",
            (m_card1, m_card2, m_relic1, m_relic2, m_gear1, m_gear2),
            commit=True
        )


def test_flush_inactive_auction_bids_preserves_active_sql_member_during_sheet_rename_lag():
    """
    Regression guard: when an active member renames in Supabase (e.g. Jujubee -> Androstane)
    before Google Sheets DB!A2:A151 finishes its 30-min sync, flush_inactive_auction_bids
    must trust authoritative Supabase Active status and auto-rename SQLite bids rather than
    falsely cancelling them as 'Cancelled (Left Guild)'.
    """
    from unittest.mock import patch

    database.init_auction_tables()
    m_id = 777666555444
    u_id = 873906216999999
    req_id = f"{m_id}-1-1"

    database.save_auction_request_units([
        {
            "request_id": req_id,
            "message_id": m_id,
            "user_id": u_id,
            "ign": "JujubeeOld",
            "team": "Elite",
            "category": "Card",
            "item": "Mirage: Orc Hero Card",
            "canonical_item": "Mirage: Orc Hero Card",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/channels/1/2/3",
            "created_at": "2026-12-06 09:33:31",
            "sheet_synced": 1,
        }
    ])

    try:
        with patch(
            "services.supabase_service.get_member_by_discord_id",
            return_value={"id": "uuid-1", "ign": "AndrostaneNew", "status": "Active"},
        ):
            # Notice 'AndrostaneNew' is NOT yet in active_roster (simulating Sheet DB lag)
            flushed = database.flush_inactive_auction_bids(["OtherActiveMember"])
            assert flushed == 0

            rec = database.get_auction_request_by_id(req_id)
            assert rec["status"] == "Pending"
            assert rec["ign"] == "AndrostaneNew"
            assert rec["sheet_synced"] == 0
    finally:
        database.execute_query("DELETE FROM auction_requests WHERE message_id = ?", (m_id,), commit=True)


def test_flush_inactive_auction_bids_prefers_supabase_over_stale_member_profile():
    """
    Regression guard: if local SQLite member_profiles has a stale IGN (e.g. '福Murderous'
    with previous_ign='Murderous') while authoritative Supabase says status='Active',
    ign='Murderous', flush_inactive_auction_bids must prioritize Supabase SSOT, heal both
    auction_requests and member_profiles to 'Murderous', and stay idempotent on repeat runs.
    """
    from unittest.mock import patch

    database.init_db()
    database.init_auction_tables()
    m_id = 777666555999
    u_id = 309250999
    req_id = f"{m_id}-1-1"

    database.execute_query(
        "INSERT OR REPLACE INTO member_profiles (user_id, ign, previous_ign, updated_at) VALUES (?, ?, ?, ?)",
        (u_id, "福Murderous", "Murderous", "2026-11-01 00:00:00"),
        commit=True,
    )
    database.save_auction_request_units([
        {
            "request_id": req_id,
            "message_id": m_id,
            "user_id": u_id,
            "ign": "福Murderous",
            "team": "Elite",
            "category": "Card",
            "item": "Mirage: Orc Hero Card",
            "canonical_item": "Mirage: Orc Hero Card",
            "unit_label": "1/1",
            "qty_total": 1,
            "status": "Pending",
            "message_link": "https://discord.com/channels/1/2/3",
            "created_at": "2026-12-06 09:33:31",
            "sheet_synced": 1,
        }
    ])

    try:
        with patch(
            "services.supabase_service.get_member_by_discord_id",
            return_value={"id": "uuid-m", "ign": "Murderous", "status": "Active"},
        ):
            flushed = database.flush_inactive_auction_bids(["Murderous"])
            assert flushed == 0

            rec = database.get_auction_request_by_id(req_id)
            assert rec["status"] == "Pending"
            assert rec["ign"] == "Murderous"
            assert rec["sheet_synced"] == 0

            prof = database.execute_query(
                "SELECT ign, previous_ign FROM member_profiles WHERE user_id = ?",
                (u_id,),
                fetch_one=True,
            )
            assert prof["ign"] == "Murderous"
            assert prof["previous_ign"] == "福Murderous"

            # Mark synced and verify idempotency even if sheet active_roster lags
            database.mark_auction_requests_synced([req_id])
            flushed_again = database.flush_inactive_auction_bids(["OtherActiveMember"])
            assert flushed_again == 0
            rec_again = database.get_auction_request_by_id(req_id)
            assert rec_again["ign"] == "Murderous"
            assert rec_again["sheet_synced"] == 1
    finally:
        database.execute_query("DELETE FROM auction_requests WHERE message_id = ?", (m_id,), commit=True)
        database.execute_query("DELETE FROM member_profiles WHERE user_id = ?", (u_id,), commit=True)







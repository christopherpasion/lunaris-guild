import logging
from datetime import datetime, timezone
from typing import List, Dict, Any, Optional
from db.connection import execute_query, get_db_connection

logger = logging.getLogger("Database.Lineups")


def init_lineups_table():
    """Initializes tactical_lineups table in SQLite and Postgres."""
    execute_query("""
        CREATE TABLE IF NOT EXISTS tactical_lineups (
            division TEXT NOT NULL,
            group_name TEXT NOT NULL,
            slot_index INTEGER NOT NULL,
            ign TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            updated_by TEXT DEFAULT 'web_officer',
            PRIMARY KEY (division, group_name, slot_index)
        );
    """)
    try:
        execute_query("CREATE INDEX IF NOT EXISTS idx_tactical_lineups_div ON tactical_lineups(division);")
    except Exception:
        pass


def save_tactical_lineup_db(division: str, parties: List[Dict[str, Any]], updated_by: str = "web_officer") -> bool:
    """
    Saves an entire division's tactical lineup structure into SQLite.
    Performs atomic replace within transaction.
    """
    init_lineups_table()
    now_str = datetime.now(timezone.utc).isoformat()
    div_clean = "Elite" if "elite" in division.lower() else "Sub"

    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM tactical_lineups WHERE LOWER(division) = LOWER(?);", (div_clean,))

        insert_count = 0
        for p in parties:
            grp = str(p.get("group", "")).strip().upper()
            if not grp:
                continue
            members = p.get("members", [])
            for idx, m in enumerate(members, start=1):
                ign = m.get("ign", "") if isinstance(m, dict) else str(m)
                ign_clean = ign.strip()
                if ign_clean:
                    cursor.execute("""
                        INSERT OR REPLACE INTO tactical_lineups (division, group_name, slot_index, ign, updated_at, updated_by)
                        VALUES (?, ?, ?, ?, ?, ?);
                    """, (div_clean, grp, idx, ign_clean, now_str, updated_by))
                    insert_count += 1

        conn.commit()
        logger.info(f"Saved tactical lineup for {div_clean} ({insert_count} slots) by {updated_by}.")
        return True
    except Exception as e:
        logger.error(f"Error saving tactical lineup to database: {e}")
        try:
            conn.rollback()
        except Exception:
            pass
        return False
    finally:
        conn.close()


def get_tactical_lineup_db(division: str = "Elite") -> List[Dict[str, Any]]:
    """
    Retrieves stored tactical lineup for a division from SQLite.
    Returns list of party dicts matching get_structured_party_layout format.
    """
    init_lineups_table()
    div_clean = "Elite" if "elite" in division.lower() else "Sub"

    rows = execute_query("""
        SELECT group_name, slot_index, ign, updated_at, updated_by
        FROM tactical_lineups
        WHERE LOWER(division) = LOWER(?)
        ORDER BY group_name ASC, slot_index ASC;
    """, (div_clean,), fetch_all=True) or []

    grouped = {}
    for r in rows:
        grp = r["group_name"] if isinstance(r, dict) else r[0]
        slot = r["slot_index"] if isinstance(r, dict) else r[1]
        ign = r["ign"] if isinstance(r, dict) else r[2]

        if grp not in grouped:
            grouped[grp] = []
        grouped[grp].append({
            "slot": slot,
            "ign": ign
        })

    parties = []
    for grp, mems in grouped.items():
        parties.append({
            "group": grp,
            "members": mems,
            "total_members": len(mems)
        })

    return parties

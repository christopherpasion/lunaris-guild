import re
import os

def test_google_apps_script_coordinates_and_parity():
    script_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "google_apps_script_roster_sync.js")
    assert os.path.exists(script_path), "google_apps_script_roster_sync.js not found in scripts/"


    with open(script_path, encoding="utf-8") as f:
        js_content = f.read()

    match = re.search(r"var PARTY_MAP = (\{.*?\});", js_content, re.DOTALL)
    assert match, "PARTY_MAP dictionary not found in JS"
    party_map_str = match.group(1)

    js_party_map = {}
    for line in party_map_str.splitlines():
        m = re.search(r'"([A-Z0-9]+)":\s*"([A-Z0-9:]+)"', line)
        if m:
            js_party_map[m.group(1)] = m.group(2)

    assert len(js_party_map) == 30, f"Expected 30 party definitions, got {len(js_party_map)}"

    # 1. Verify Kid's party (FLEX 4): K18 -> H14:H18
    assert js_party_map["K18"] == "H14:H18", f"K18 expected H14:H18, got {js_party_map.get('K18')}"

    # 2. Verify all 12 Elite Parties (K11 to K22)
    elite_cols = ["B", "D", "F", "H"]
    elite_row_groups = [(6, 10), (14, 18), (22, 26)]
    k_idx = 11
    for sr, er in elite_row_groups:
        for c in elite_cols:
            expected = f"{c}{sr}:{c}{er}"
            actual = js_party_map.get(f"K{k_idx}")
            assert actual == expected, f"Mismatch for K{k_idx}: expected {expected}, got {actual}"
            k_idx += 1

    # 3. Verify all 18 Sub Parties (Z8 to Z25)
    sub_cols = ["M", "O", "Q", "S", "U", "W"]
    sub_row_groups = [(6, 10), (13, 17), (20, 24)]
    z_idx = 8
    for sr, er in sub_row_groups:
        for c in sub_cols:
            expected = f"{c}{sr}:{c}{er}"
            actual = js_party_map.get(f"Z{z_idx}")
            assert actual == expected, f"Mismatch for Z{z_idx}: expected {expected}, got {actual}"
            z_idx += 1


    # 4. Verify no lightning icon ⚡ in numberFormat patterns
    assert '" ⚡"' not in js_content and '⚡"' not in js_content, "Lightning icon (⚡) found in formatting patterns! Must remain stripped."

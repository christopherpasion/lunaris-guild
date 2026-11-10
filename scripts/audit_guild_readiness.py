import os
import sys
import re
import json
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
import services.sheets as ss

def parse_number(val):
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.upper() in ('N/A', '-', 'NONE', 'NULL', 'UNKNOWN'):
        return None
    # Extract first sequence of digits possibly with commas/decimals
    m = re.search(r'[\d,]+(?:\.\d+)?', s)
    if m:
        try:
            return float(m.group(0).replace(',', ''))
        except ValueError:
            return None
    return None

PILOT_ALIASES = {
    '天使kid': 'kid', 'ssssssssssssss': 'sssss', 'sssssssssssss': 'sssss',
    'arte爱': 'arte', '爱jia': 'jia', 'jei': 'ljei', 'wtfudgetv': 'wtfudge?!',
    'cunnilingus爱': 'cunnilingus', '[ssr]-ez2get': 'ez2get', 'snowwhite': 'snowhite',
    'faarroouuuqkk': 'faarrooouuuqkk', 'shi-hurasaki': 'shi-murasaki', '神emiya': 'emiya',
    'grood神様': 'grood', '上帝joshii': 'joshii', '海kavz': 'kavz', 'chelsea紫色': 'chelsea',
    'naofumiii': 'naofumi', 'fukikomikoto': 'fukikomikoto', 'snoogle': 'snoogle', 'chimken': 'chimken',
    # Confirmed pilot identity mappings
    'yuckfou': 'sykoジ',
    'dongkiee': '6th',
    'halimawumeut': 'wtfudge?!',
    'oha': 'nyxen',
    'gord': 'wizmeralda',
    'doujin': 'doujin-',
    'mozarx': 'mozarx!',
    'k u r a p i k a': 'kurapika',
    'magzy progresz': 'magzy',
    'edcheel': 'edchelito'
}

def parse_levels(val):
    if val is None:
        return []
    s = str(val).strip()
    if not s or s.upper() in ('N/A', '-', 'NONE', 'NULL', 'UNKNOWN'):
        return []
    # Find all integers between 20 and 150
    nums = re.findall(r'\b\d+\b', s)
    return [int(n) for n in nums if 20 <= int(n) <= 150]

def load_data():
    base_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "submissions")
    
    # 1. Load Master Sheet GL & DB (Strictly Read-Only)
    print("Connecting to Google Sheets (Read-Only)...", flush=True)
    client = ss.get_gspread_client()
    sh = client.open_by_key(config.MASTER_ROSTER_SHEET_ID)
    
    ws_gl = sh.worksheet("GL")
    gl_data = ws_gl.get_all_values()
    
    # Extract 60 Elite and 89 Sub slots
    roster = []
    # Elite slots
    for r_range in [(5, 10), (13, 18), (21, 26)]:
        for r in range(r_range[0], r_range[1]):
            for c_idx in [1, 3, 5, 7]:
                val = ss.clean_pilot_name(gl_data[r][c_idx]).strip()
                h_row = 4 if r < 10 else (12 if r < 18 else 20)
                pname = "ELITE " + gl_data[h_row][c_idx].strip()
                if val and val != '-':
                    roster.append({"pilot": val, "party": pname, "division": "Elite"})

    # Sub slots
    for r_range, h_row in [((5, 10), 4), ((12, 17), 11), ((19, 24), 18)]:
        for r in range(r_range[0], r_range[1]):
            for c_idx in [12, 14, 16, 18, 20, 22]:
                val = ss.clean_pilot_name(gl_data[r][c_idx]).strip()
                pname = "SUB " + gl_data[h_row][c_idx].strip()
                if val and val != '-':
                    roster.append({"pilot": val, "party": pname, "division": "Sub"})

    # Load DB Tab
    ws_db = sh.worksheet("DB")
    db_data = ws_db.get_all_values()
    db_headers = db_data[0]
    db_map = {}
    for r in db_data[1:]:
        if r and r[0].strip():
            raw_ign = r[0].strip()
            clean = ss.clean_pilot_name(raw_ign).lower()
            rec = {db_headers[i]: r[i] if i < len(r) else "" for i in range(len(db_headers))}
            rec["raw_ign"] = raw_ign
            db_map[clean] = rec

    # 2. Load Harvested OCR Audit Cache
    cache_path = os.path.join(base_dir, "ocr_audit_cache.json")
    ocr_cache = {}
    if os.path.exists(cache_path):
        with open(cache_path, encoding="utf-8") as f:
            ocr_cache = json.load(f)

    # Load harvested threads metadata to map thread_id -> ign/mode
    threads_path = os.path.join(base_dir, "harvested_threads.json")
    thread_meta = {}
    if os.path.exists(threads_path):
        with open(threads_path, encoding="utf-8") as f:
            t_list = json.load(f)
            for t in t_list:
                th_id = str(t.get("thread_id"))
                thread_meta[th_id] = t

    # Build member OCR map
    ocr_by_pilot = {}
    for th_id, audit in ocr_cache.items():
        tm = thread_meta.get(th_id, {})
        ign = tm.get("ign", "")
        clean_ign = ss.clean_pilot_name(ign).lower()
        mapped_ign = PILOT_ALIASES.get(clean_ign, clean_ign)
        mode = tm.get("mode", "").upper()
        # If member submitted multiple, keep complete or latest
        for key in (clean_ign, mapped_ign):
            if key not in ocr_by_pilot or audit.get("is_complete"):
                ocr_by_pilot[key] = {
                    "audit": audit,
                    "mode": mode,
                    "thread_name": tm.get("thread_name", ""),
                    "thread_id": th_id
                }

    return roster, db_map, ocr_by_pilot

def evaluate_member(m, db_map, ocr_by_pilot):
    pilot = m["pilot"]
    div = m["division"]
    party = m["party"]
    
    clean_p = ss.clean_pilot_name(pilot).lower()
    lookup_key = PILOT_ALIASES.get(clean_p, clean_p)
    
    db_rec = db_map.get(lookup_key, {}) or db_map.get(clean_p, {})
    cls = db_rec.get("CLASS", "Unknown")
    db_role = db_rec.get("ROLE", "").upper()
    gr_val = parse_number(db_rec.get("GEAR RATING"))
    
    # Check OCR
    ocr_info = ocr_by_pilot.get(lookup_key, {}) or ocr_by_pilot.get(clean_p, {})
    ocr_audit = ocr_info.get("audit", {})
    ocr_stats = ocr_audit.get("extracted_stats", {})
    mode = ocr_info.get("mode", "")
    
    # Role determination
    # 1. Priest
    if "PRIEST" in cls.upper():
        role_type = "PRIEST"
    # 2. Paladin / Knight (Tank)
    elif "PALADIN" in cls.upper() or "KNIGHT" in cls.upper():
        role_type = "TANK"
    # 3. DPS vs Other Utility
    elif mode == "DPS" or db_role == "DPS" or any(dps_c in cls.upper() for dps_c in ["SNIPER", "ASSASSIN", "REBEL", "CHAMPION"]):
        role_type = "DPS"
    elif mode == "UTIL" or db_role == "UTIL":
        role_type = "OTHER_UTIL"
    else:
        role_type = "DPS"

    # Stat resolution: Fresh OCR first, then Sheet DB fallback
    # HP
    hp_ocr = parse_number(ocr_stats.get("hp"))
    hp_sheet = parse_number(db_rec.get("HP"))
    hp = hp_ocr if hp_ocr is not None else hp_sheet
    hp_src = "OCR" if hp_ocr is not None else ("Sheet" if hp_sheet is not None else "None")

    # ATK & MATK
    atk_ocr = parse_number(ocr_stats.get("atk"))
    atk_sheet = parse_number(db_rec.get("BASE ATK"))
    atk = atk_ocr if atk_ocr is not None else atk_sheet
    
    matk_ocr = parse_number(ocr_stats.get("matk"))
    matk_sheet = parse_number(db_rec.get("BASE MATK"))
    matk = matk_ocr if matk_ocr is not None else matk_sheet

    # DEF & MDEF
    def_ocr = parse_number(ocr_stats.get("def"))
    def_sheet = parse_number(db_rec.get("DEF"))
    defn = def_ocr if def_ocr is not None else def_sheet

    mdef_ocr = parse_number(ocr_stats.get("mdef"))
    mdef_sheet = parse_number(db_rec.get("MDEF"))
    mdef = mdef_ocr if mdef_ocr is not None else mdef_sheet

    # Enhancements
    w_enh_list = parse_levels(ocr_stats.get("weapon_enhance")) or parse_levels(db_rec.get("Enhancement Weapon"))
    a_enh_list = parse_levels(ocr_stats.get("armor_enhance")) or parse_levels(db_rec.get("Enhancement Armor"))
    acc_enh_list = parse_levels(ocr_stats.get("acc_enhance")) or parse_levels(db_rec.get("Enhancement Accessories"))
    
    w_enh = max(w_enh_list) if w_enh_list else None # Main weapon enhancement level
    a_enh_min = min(a_enh_list) if a_enh_list else None
    acc_enh_min = min(acc_enh_list) if acc_enh_list else None

    # Refinement (Reference)
    w_ref = ocr_stats.get("weapon_refine", "-")

    # Evaluation Flags
    failures = []
    missing_data = []

    # 1. Gear Rating check (Min 37,000)
    if gr_val is None:
        missing_data.append("Gear Rating (GR)")
    elif gr_val < 37000:
        failures.append(f"GR {int(gr_val):,} < 37,000 ({int(gr_val - 37000):,})")

    # 2. Raw Stats check
    if hp is None:
        missing_data.append("Raw HP")
    if defn is None:
        missing_data.append("DEF")
    if mdef is None:
        missing_data.append("MDEF")

    if role_type == "DPS":
        # HP >= 80,000
        if hp is not None and hp < 80000:
            failures.append(f"HP {int(hp):,} < 80,000 ({int(hp - 80000):,})")
        # ATK or MATK >= 2,800
        max_atk = max(atk or 0, matk or 0)
        if atk is None and matk is None:
            missing_data.append("ATK/MATK")
        elif max_atk < 2800:
            failures.append(f"ATK/MATK {int(max_atk):,} < 2,800 ({int(max_atk - 2800):,})")
        # DEF >= 500
        if defn is not None and defn < 500:
            failures.append(f"DEF {int(defn)} < 500 ({int(defn - 500)})")
        # MDEF >= 300
        if mdef is not None and mdef < 300:
            failures.append(f"MDEF {int(mdef)} < 300 ({int(mdef - 300)})")

    elif role_type == "PRIEST":
        # HP >= 95,000
        if hp is not None and hp < 95000:
            failures.append(f"HP {int(hp):,} < 95,000 ({int(hp - 95000):,})")
        # MATK >= 2,200
        if matk is None:
            missing_data.append("MATK")
        elif matk < 2200:
            failures.append(f"MATK {int(matk):,} < 2,200 ({int(matk - 2200):,})")
        # DEF >= 600
        if defn is not None and defn < 600:
            failures.append(f"DEF {int(defn)} < 600 ({int(defn - 600)})")
        # MDEF >= 350
        if mdef is not None and mdef < 350:
            failures.append(f"MDEF {int(mdef)} < 350 ({int(mdef - 350)})")

    elif role_type == "TANK":
        # HP >= 105,000
        if hp is not None and hp < 105000:
            failures.append(f"HP {int(hp):,} < 105,000 ({int(hp - 105000):,})")
        # DEF >= 750
        if defn is not None and defn < 750:
            failures.append(f"DEF {int(defn)} < 750 ({int(defn - 750)})")
        # MDEF >= 350
        if mdef is not None and mdef < 350:
            failures.append(f"MDEF {int(mdef)} < 350 ({int(mdef - 350)})")

    elif role_type == "OTHER_UTIL":
        # HP >= 85,000
        if hp is not None and hp < 85000:
            failures.append(f"HP {int(hp):,} < 85,000 ({int(hp - 85000):,})")
        # DEF >= 500
        if defn is not None and defn < 500:
            failures.append(f"DEF {int(defn)} < 500 ({int(defn - 500)})")
        # MDEF >= 300
        if mdef is not None and mdef < 300:
            failures.append(f"MDEF {int(mdef)} < 300 ({int(mdef - 300)})")

    # 3. Enhancement Requirements
    # Weapon: Level 60
    if w_enh is None:
        missing_data.append("Weapon Enh")
    elif w_enh < 60:
        failures.append(f"Weapon Enh {w_enh} < 60 ({w_enh - 60})")

    # Accessories: Level 60
    if acc_enh_min is None:
        missing_data.append("Acc Enh")
    elif acc_enh_min < 60:
        failures.append(f"Acc Enh min {acc_enh_min} < 60 ({acc_enh_min - 60})")

    # Armor: Level 50
    if a_enh_min is None:
        missing_data.append("Armor Enh")
    elif a_enh_min < 50:
        failures.append(f"Armor Enh min {a_enh_min} < 50 ({a_enh_min - 50})")

    # Status classification
    if failures:
        status = "FAIL"
    elif missing_data:
        status = "INCOMPLETE_DATA"
    else:
        status = "PASS"

    return {
        "pilot": pilot,
        "division": div,
        "party": party,
        "class": cls,
        "role_category": role_type,
        "status": status,
        "gear_rating": int(gr_val) if gr_val else None,
        "hp": int(hp) if hp else None,
        "hp_source": hp_src,
        "atk": int(atk) if atk else None,
        "matk": int(matk) if matk else None,
        "def": int(defn) if defn else None,
        "mdef": int(mdef) if mdef else None,
        "weapon_enhance": w_enh,
        "weapon_enhance_list": w_enh_list,
        "armor_enhance_list": a_enh_list,
        "acc_enhance_list": acc_enh_list,
        "weapon_refine": w_ref,
        "failures": failures,
        "missing_data": missing_data
    }

def main():
    base_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "submissions")
    roster, db_map, ocr_by_pilot = load_data()
    print(f"Loaded {len(roster)} GL active lineup members. Beginning compliance evaluation...", flush=True)

    results = []
    for m in roster:
        res = evaluate_member(m, db_map, ocr_by_pilot)
        results.append(res)

    def div_sort_key(item):
        div_order = {"Elite": 0, "Sub": 1}
        status_order = {"FAIL": 0, "INCOMPLETE_DATA": 1, "PASS": 2}
        return (div_order.get(item["division"], 2), status_order.get(item["status"], 3), item["party"], item["pilot"])

    results.sort(key=div_sort_key)

    # Save JSON Dataset
    out_json = os.path.join(base_dir, "guild_readiness_audit_report_2026-09-19.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    # Generate Formatted Markdown Report
    out_md = os.path.join(base_dir, "guild_readiness_audit_report_2026-09-19.md")
    with open(out_md, "w", encoding="utf-8") as f:
        f.write("# Guild League Readiness & Requirement Compliance Audit\n\n")
        f.write("**Generated Date:** 2026-09-19  \n")
        f.write(f"**Total Active Lineup Evaluated:** {len(results)} (Elite: 60, Sub: 89)  \n")
        f.write("**Data Sources:** Master Google Sheet (`DB` Tab, Read-Only) + Fresh Discord OCR Submissions  \n\n")

        f.write("## 1. Executive Compliance Summary\n\n")
        f.write("| Division | ✅ Meets All (PASS) | ❌ Below Requirements (FAIL) | ⚠️ Incomplete / Missing Data | Total Roster |\n")
        f.write("| :--- | :---: | :---: | :---: | :---: |\n")

        for div in ["Elite", "Sub"]:
            div_items = [x for x in results if x["division"] == div]
            p_cnt = sum(1 for x in div_items if x["status"] == "PASS")
            f_cnt = sum(1 for x in div_items if x["status"] == "FAIL")
            m_cnt = sum(1 for x in div_items if x["status"] == "INCOMPLETE_DATA")
            f.write(f"| **{div} Division** | **{p_cnt}** ({p_cnt*100//len(div_items)}%) | **{f_cnt}** ({f_cnt*100//len(div_items)}%) | **{m_cnt}** ({m_cnt*100//len(div_items)}%) | **{len(div_items)}** |\n")

        total_pass = sum(1 for x in results if x["status"] == "PASS")
        total_fail = sum(1 for x in results if x["status"] == "FAIL")
        total_miss = sum(1 for x in results if x["status"] == "INCOMPLETE_DATA")
        f.write(f"| **Total Active Guild** | **{total_pass}** ({total_pass*100//len(results)}%) | **{total_fail}** ({total_fail*100//len(results)}%) | **{total_miss}** ({total_miss*100//len(results)}%) | **{len(results)}** |\n\n")

        f.write("---\n\n")

        # Section 2: FAILED Members
        f.write("## 2. ❌ Members Below Requirements (Action Required)\n\n")
        f.write("> Members who have recorded stats/enhancements, but fail one or more baseline guild requirements.\n\n")

        for div in ["Elite", "Sub"]:
            failed_div = [x for x in results if x["division"] == div and x["status"] == "FAIL"]
            f.write(f"### {div} Division — Failed Requirements ({len(failed_div)} members)\n\n")
            if not failed_div:
                f.write("*None*\n\n")
                continue
            f.write("| Pilot / IGN | Party | Class | GR | Role | Unmet Requirements (Deficit) | Current Stats (HP / ATK / DEF / Enh) |\n")
            f.write("| :--- | :--- | :--- | :---: | :---: | :--- | :--- |\n")
            for x in failed_div:
                fail_str = "<br>• ".join(x["failures"])
                hp_str = f"{x['hp']:,}" if x['hp'] else "-"
                atk_str = f"{max(x['atk'] or 0, x['matk'] or 0):,}" if (x['atk'] or x['matk']) else "-"
                def_str = f"{x['def']}/{x['mdef']}" if (x['def'] and x['mdef']) else "-"
                enh_str = f"W:{x['weapon_enhance'] or '-'}, Acc:{min(x['acc_enhance_list']) if x['acc_enhance_list'] else '-'}, A:{min(x['armor_enhance_list']) if x['armor_enhance_list'] else '-'}"
                f.write(f"| **{x['pilot']}** | {x['party']} | {x['class']} | {x['gear_rating']:,} | `{x['role_category']}` | • {fail_str} | HP:{hp_str}<br>ATK:{atk_str}<br>DEF:{def_str}<br>{enh_str} |\n")
            f.write("\n")

        f.write("---\n\n")

        # Section 3: INCOMPLETE Data Members
        f.write("## 3. ⚠️ Members with Incomplete / Missing Data\n\n")
        f.write("> Active roster members whose Gear Rating passes (>= 37k), but are missing specific raw stats or enhancement proofs.\n\n")

        for div in ["Elite", "Sub"]:
            miss_div = [x for x in results if x["division"] == div and x["status"] == "INCOMPLETE_DATA"]
            f.write(f"### {div} Division — Incomplete Records ({len(miss_div)} members)\n\n")
            if not miss_div:
                f.write("*None*\n\n")
                continue
            f.write("| Pilot / IGN | Party | Class | GR | Missing Audit Items | Recorded Stats |\n")
            f.write("| :--- | :--- | :--- | :---: | :--- | :--- |\n")
            for x in miss_div:
                miss_str = ", ".join(x["missing_data"])
                hp_str = f"HP: {x['hp']:,}" if x['hp'] else "HP: N/A"
                f.write(f"| **{x['pilot']}** | {x['party']} | {x['class']} | {x['gear_rating']:,} | **{miss_str}** | {hp_str} |\n")
            f.write("\n")

        f.write("---\n\n")

        # Section 4: PASSED Members
        f.write("## 4. ✅ Members Meeting All Requirements (PASSED)\n\n")
        f.write("> Members who fully satisfy or exceed all guild standards (GR >= 37k, Raw Stats, Enhancements W:60, Acc:60, Armor:50).\n\n")

        for div in ["Elite", "Sub"]:
            pass_div = [x for x in results if x["division"] == div and x["status"] == "PASS"]
            f.write(f"### {div} Division — Passed All Standards ({len(pass_div)} members)\n\n")
            if not pass_div:
                f.write("*None*\n\n")
                continue
            f.write("| Pilot / IGN | Party | Class | GR | Role | HP | ATK / MATK | DEF / MDEF | Enhancements (W / Acc / A) |\n")
            f.write("| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |\n")
            for x in pass_div:
                hp_str = f"{x['hp']:,}"
                atk_val = max(x['atk'] or 0, x['matk'] or 0)
                atk_str = f"{atk_val:,}"
                def_str = f"{x['def']} / {x['mdef']}"
                w_e = x['weapon_enhance']
                acc_e = "/".join(str(v) for v in x['acc_enhance_list'])
                a_e = "/".join(str(v) for v in x['armor_enhance_list'])
                f.write(f"| **{x['pilot']}** | {x['party']} | {x['class']} | {x['gear_rating']:,} | `{x['role_category']}` | {hp_str} | {atk_str} | {def_str} | W:{w_e}, Acc:{acc_e}, A:{a_e} |\n")
            f.write("\n")

    print("\n" + "=" * 60)
    print("COMPLIANCE AUDIT SUMMARY")
    print("=" * 60)
    print(f"Total Active Lineup Members: {len(results)}")
    print(f"Passed All Standards:        {total_pass} ({total_pass*100//len(results)}%)")
    print(f"Below Requirements (FAIL):   {total_fail} ({total_fail*100//len(results)}%)")
    print(f"Incomplete / Missing Data:   {total_miss} ({total_miss*100//len(results)}%)")
    print(f"Saved Markdown Report:       {out_md}")
    print(f"Saved JSON Dataset:          {out_json}")
    print("=" * 60)

if __name__ == "__main__":
    main()

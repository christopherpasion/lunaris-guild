import os
import sys
import io
import json
import time
import base64
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
import services.sheets as ss

API_KEYS = config.get_gemini_api_keys()

def query_gemini_submission(folder_path, ign, mode, retries=3):
    files = sorted([f for f in os.listdir(folder_path) if f.lower().endswith(('.png', '.jpg', '.jpeg', '.webp'))])
    if not files:
        return {
            "has_base_stats": False,
            "has_attributes": False,
            "has_enhancements": False,
            "is_legible": False,
            "is_complete": False,
            "missing_items": ["No screenshots uploaded"],
            "quality_notes": "Zero screenshots uploaded in thread.",
            "extracted_stats": {}
        }
        
    parts = []
    # Up to 8 images per submission
    for f in files[:8]:
        p = os.path.join(folder_path, f)
        try:
            im = Image.open(p).convert("RGB")
            if max(im.width, im.height) > 1280:
                im.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=85)
            b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
            parts.append({"inlineData": {"mimeType": "image/jpeg", "data": b64}})
        except Exception:
            pass

    role_context = "DPS" if mode.lower() == "dps" else "Utility / Support"
    prompt = (
        f"You are an expert Ragnarok guild reviewer auditing member progress screenshots for {ign} ({role_context} class).\n"
        "Official Guild Submission Requirements:\n"
        "1. Base Stats (HP, SP, ATK/M.ATK, DEF, M.DEF, etc.) - typically on 'Basic Information' or 'Character Info' tab.\n"
        "2. Attributes / Details (DMG Bonus%, MDMG Bonus%, P.ATK%, M.ATK%, Ignore DEF/MDEF%, Reductions, Healing%, etc.) - on 'Detailed Stats' / 'Advanced Stats' / 'Other Attributes'.\n"
        "3. Equipment Enhancements: Valid if EITHER the Blacksmith 'Enhance' tab is shown, OR the character's 'Inventory / Gear Overview' screen is shown where gear slots display enhancement levels at the top-right corner of each icon (e.g. 66, 63, 60, 56, 53, 52, 47, 48, 49).\n\n"
        "GEAR SLOTS GUIDE for Inventory / Gear screen:\n"
        "- Left column slot 3 is the WEAPON. The level shown in its top-right (or above refine badge) is Weapon Enhancement (e.g. Level 63).\n"
        "- Armor slots: Clothes/Armor (left slot 4), Shield (right slot 2), Cape/Garment (right slot 3), Shoes (right slot 4 or left slot 5). Record these as 'clothes, cape, shoes' or all visible armor levels (e.g. '47, 48, 49').\n"
        "- Accessories: The two bottom jewelry slots (left slot 5/bottom and right slot 5/bottom). Record as 'acc1, acc2' (e.g. '49, 49').\n\n"
        "Carefully audit all attached screenshots and output JSON with this EXACT structure:\n"
        "{\n"
        "  \"has_base_stats\": true/false,\n"
        "  \"has_attributes\": true/false,\n"
        "  \"has_enhancements\": true/false,\n"
        "  \"is_legible\": true/false,\n"
        "  \"is_complete\": true/false,\n"
        "  \"missing_items\": [\"...\"],\n"
        "  \"quality_notes\": \"Summary of quality, buffs if visible, or hard-to-read elements\",\n"
        "  \"extracted_stats\": {\n"
        "     \"hp\": \"...\", \"sp\": \"...\", \"atk\": \"...\", \"matk\": \"...\", \"def\": \"...\", \"mdef\": \"...\",\n"
        "     \"ignore_def\": \"...\", \"ignore_mdef\": \"...\", \"dmg_bonus\": \"...\", \"mdmg_bonus\": \"...\",\n"
        "     \"patk_pct\": \"...\", \"matk_pct\": \"...\", \"healing_pct\": \"...\",\n"
        "     \"weapon_enhance\": \"...\", \"armor_enhance\": \"...\", \"acc_enhance\": \"...\",\n"
        "     \"weapon_refine\": \"...\", \"armor_refine\": \"...\", \"acc_refine\": \"...\"\n"
        "  }\n"
        "}\n"
        "CRITICAL Distinction between Enhancements and Refinements:\n"
        "- Refinements have a '+' in red/orange text badges in the bottom-left corner of each gear slot (e.g. +11, +12, +15, +16). Put these in weapon_refine, armor_refine, acc_refine.\n"
        "- Enhancements are plain numbers in the range 40 to 75 (e.g. 66, 63, 60, 56, 53, 52, 47, 48, 49) in the top-right box of each gear slot on the Inventory screen, OR on the Blacksmith Enhance tab (e.g. 'Enhance Lv. 60'). Put these in weapon_enhance, armor_enhance, acc_enhance. DO NOT put refine values (+X) into enhancement fields!\n"
        "Rules:\n"
        "- has_enhancements MUST be set to true if EITHER the Enhance tab is shown OR the Inventory / Gear screen showing equipped gear with top-right enhancement levels (40-75) is present.\n"
        "- Extract all visible specials (e.g. P.ATK%, M.ATK%, Healing%). If not present, set to null or 'N/A'.\n"
        "- If base stats are missing, set them to null or 'N/A' but STILL accurately extract attributes and enhancements!\n"
        "- is_complete is ONLY true if has_base_stats AND has_attributes AND has_enhancements are all true and is_legible is true.\n"
        "- If missing any of the 3 requirements, list each missing requirement in missing_items.\n"
        "- If images are blurry, cut off, or illegible, set is_legible to false and describe in quality_notes.\n"
        "- Return ONLY the JSON object, no markdown ticks."
    )
    
    content_parts = [{"text": prompt}] + parts
    payload = json.dumps({
        "contents": [{"parts": content_parts}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.0}
    }).encode("utf-8")
    
    for attempt in range(retries):
        for key in API_KEYS:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json", "x-goog-api-key": key}
            )
            try:
                with urllib.request.urlopen(req, timeout=35) as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                    txt = res["candidates"][0]["content"]["parts"][0]["text"].strip()
                    if txt.startswith("```"):
                        lines = txt.splitlines()
                        if lines[0].startswith("```"): lines = lines[1:]
                        if lines and lines[-1].startswith("```"): lines = lines[:-1]
                        txt = "\n".join(lines).strip()
                    return json.loads(txt)
            except urllib.error.HTTPError as he:
                if he.code == 429:
                    time.sleep(2.5)
                else:
                    time.sleep(1.0)
            except Exception:
                time.sleep(1.0)
            
    return {
        "has_base_stats": False, "has_attributes": False, "has_enhancements": False,
        "is_legible": False, "is_complete": False,
        "missing_items": ["OCR API connection error"],
        "quality_notes": "Failed to analyze screenshots after retries.",
        "extracted_stats": {}
    }

def load_roster_lineup():
    client = ss.get_gspread_client()
    sh = client.open_by_key("1Qdorrdue5l7iL6UN2KElxpJVxv0Kyo2UPupe9HQVv8o")
    
    ws_gl = sh.worksheet("GL")
    gl_data = ws_gl.get_all_values()
    
    elite_map = {}
    for r_range in [(5, 10), (13, 18), (21, 26)]:
        for r in range(r_range[0], r_range[1]):
            for c_idx in [1, 3, 5, 7]:
                val = ss.clean_pilot_name(gl_data[r][c_idx]).strip()
                h_row = 4 if r < 10 else (12 if r < 18 else 20)
                pname = "ELITE " + gl_data[h_row][c_idx].strip()
                if val and val != '-':
                    elite_map[val.lower()] = {"pilot": val, "party": pname, "division": "Elite"}

    sub_map = {}
    for r_range, h_row in [((5, 10), 4), ((12, 17), 11), ((19, 24), 18)]:
        for r in range(r_range[0], r_range[1]):
            for c_idx in [12, 14, 16, 18, 20, 22]:
                val = ss.clean_pilot_name(gl_data[r][c_idx]).strip()
                pname = "SUB " + gl_data[h_row][c_idx].strip()
                if val and val != '-':
                    sub_map[val.lower()] = {"pilot": val, "party": pname, "division": "Sub"}

    ws_db = sh.worksheet("DB")
    db_data = ws_db.get_all_values()
    db_members = {}
    for r in db_data[1:]:
        if len(r) >= 2 and r[0].strip():
            raw_ign = r[0].strip()
            clean = ss.clean_pilot_name(raw_ign).strip()
            cls = r[1].strip() if len(r) > 1 else "Unknown"
            db_members[clean.lower()] = {"pilot": clean, "ign": raw_ign, "class": cls}
            
    return elite_map, sub_map, db_members

def resolve_pilot_and_division(ign, elite_map, sub_map, db_members):
    clean = ss.clean_pilot_name(ign).strip()
    low = clean.lower()
    
    aliases = {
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
    key = aliases.get(low, low)
    
    pilot = clean
    division = "Sub"
    party = "Unassigned"
    cls = "Unknown"
    
    if key in db_members:
        pilot = db_members[key]["pilot"]
        cls = db_members[key]["class"]
    elif low in db_members:
        pilot = db_members[low]["pilot"]
        cls = db_members[low]["class"]
        
    if key in elite_map:
        pilot = elite_map[key]["pilot"]
        division = "Elite"
        party = elite_map[key]["party"]
    elif low in elite_map:
        pilot = elite_map[low]["pilot"]
        division = "Elite"
        party = elite_map[low]["party"]
    elif key in sub_map:
        pilot = sub_map[key]["pilot"]
        division = "Sub"
        party = sub_map[key]["party"]
    elif low in sub_map:
        pilot = sub_map[low]["pilot"]
        division = "Sub"
        party = sub_map[low]["party"]
        
    return pilot, division, party, cls

def main():
    base_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "submissions")
    json_path = os.path.join(base_dir, "harvested_threads.json")
    
    if not os.path.exists(json_path):
        print(f"Error: {json_path} not found!")
        return
        
    with open(json_path, encoding="utf-8") as f:
        threads = json.load(f)
        
    print(f"Loaded {len(threads)} harvested threads.", flush=True)
    
    print("Loading Roster and GL Lineups from Google Sheets (Read-Only)...", flush=True)
    elite_map, sub_map, db_members = load_roster_lineup()
    print(f"Loaded {len(elite_map)} Elite slots, {len(sub_map)} Sub slots, {len(db_members)} DB members.", flush=True)
    

    
    threads_with_screens = [t for t in threads if t.get("has_screenshots")]
    print(f"Total threads with screenshots to audit: {len(threads_with_screens)}", flush=True)

    # Load cache


    cache_path = os.path.join(base_dir, "ocr_audit_cache.json")
    audit_cache = {}
    if os.path.exists(cache_path):
        try:
            with open(cache_path, encoding="utf-8") as f:
                raw_cache = json.load(f)
            # Keep only entries that already separate refine and enhance
            for k, v in raw_cache.items():
                if "weapon_refine" in v.get("extracted_stats", {}):
                    audit_cache[k] = v
            print(f"Loaded {len(audit_cache)} cached OCR audits with Refine separation. Remaining {len(threads_with_screens) - len(audit_cache)} will be re-evaluated.", flush=True)
        except Exception:
            pass

    threads_with_screens = [t for t in threads if t.get("has_screenshots")]
    print(f"Total threads with screenshots to audit: {len(threads_with_screens)}", flush=True)
    
    def process_thread(th):
        th_id = str(th["thread_id"])
        ign = th["ign"]
        mode = th["mode"]
        files = th.get("downloaded_files", [])
        
        if th_id in audit_cache:
            return th_id, audit_cache[th_id]
            
        if not files:
            res = {
                "has_base_stats": False, "has_attributes": False, "has_enhancements": False,
                "is_legible": False, "is_complete": False,
                "missing_items": ["No screenshots uploaded"],
                "quality_notes": "No screenshots uploaded in thread.",
                "extracted_stats": {}
            }
            return th_id, res
            
        folder_path = os.path.dirname(files[0])
        res = query_gemini_submission(folder_path, ign, mode)
        return th_id, res

    to_process = [t for t in threads_with_screens if str(t["thread_id"]) not in audit_cache]
    print(f"Items needing OCR analysis: {len(to_process)} (Cached valid: {len(threads_with_screens) - len(to_process)})\n", flush=True)
    
    completed_count = 0
    # Use max_workers=2 with pacing to prevent 429 rate limit errors
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = {executor.submit(process_thread, t): t for t in to_process}
        for fut in as_completed(futures):
            th = futures[fut]
            try:
                th_id, res = fut.result()
                audit_cache[th_id] = res
                completed_count += 1
                status_icon = "✅" if res.get("is_complete") else "⚠️"
                print(f"[{completed_count:2d}/{len(to_process)}] #{th['thread_name']:<24} -> {status_icon} Complete: {str(res.get('is_complete')):<5} | Missing: {res.get('missing_items')}", flush=True)
                
                if completed_count % 3 == 0:
                    with open(cache_path, "w", encoding="utf-8") as f:
                        json.dump(audit_cache, f, indent=2, ensure_ascii=False)
                time.sleep(1.0)
            except Exception as e:
                print(f"Error processing {th['thread_name']}: {e}", flush=True)

    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(audit_cache, f, indent=2, ensure_ascii=False)
    print(f"\n✅ All {len(threads_with_screens)} OCR Audits Complete! Saved to {cache_path}", flush=True)

    # Compile Categories
    clicked_no_screens = []
    submitted_incomplete = []
    submitted_complete = []
    pilots_opened_threads = set()
    
    for th in threads:
        th_id = str(th["thread_id"])
        ign = th["ign"]
        pilot, div, party, cls = resolve_pilot_and_division(ign, elite_map, sub_map, db_members)
        pilots_opened_threads.add(pilot.lower())
        pilots_opened_threads.add(ss.clean_pilot_name(ign).lower())
        
        has_screens = th.get("has_screenshots", False)
        if not has_screens or len(th.get("downloaded_files", [])) == 0:
            clicked_no_screens.append({
                "pilot": pilot,
                "ign": ign,
                "division": div,
                "party": party,
                "class": cls,
                "mode": th["mode"].upper(),
                "thread_name": th["thread_name"],
                "thread_id": th["thread_id"],
                "user_notes": " ".join(th.get("user_text_notes", [])) or "No message sent"
            })
        else:
            audit = audit_cache.get(th_id, {})
            ext_stats = audit.get("extracted_stats", {}) or {}

            def _has_verified_field(val) -> bool:
                if val is None:
                    return False
                s = str(val).strip()
                if not s:
                    return False
                return s.lower() not in (
                    "-", "n/a", "na", "none", "null", "unknown",
                    "not visible", "not provided", "not shown", "missing"
                )

            missing_list = list(audit.get("missing_items") or [])
            if not _has_verified_field(ext_stats.get("hp")):
                if "HP" not in missing_list:
                    missing_list.append("HP")
            if not (_has_verified_field(ext_stats.get("atk")) or _has_verified_field(ext_stats.get("matk"))):
                if "ATK/MATK" not in missing_list:
                    missing_list.append("ATK/MATK")
            if not (_has_verified_field(ext_stats.get("def")) and _has_verified_field(ext_stats.get("mdef"))):
                if "DEF/MDEF" not in missing_list:
                    missing_list.append("DEF/MDEF")
            if not (_has_verified_field(ext_stats.get("dmg_bonus")) or _has_verified_field(ext_stats.get("mdmg_bonus"))):
                if "DMG/MDMG%" not in missing_list:
                    missing_list.append("DMG/MDMG%")
            if not _has_verified_field(ext_stats.get("weapon_enhance")):
                if "Weapon Enhancement" not in missing_list:
                    missing_list.append("Weapon Enhancement")
            if not _has_verified_field(ext_stats.get("armor_enhance")):
                if "Armor Enhancement" not in missing_list:
                    missing_list.append("Armor Enhancement")
            if not _has_verified_field(ext_stats.get("acc_enhance")):
                if "Accessory Enhancement" not in missing_list:
                    missing_list.append("Accessory Enhancement")

            is_comp = bool(
                audit.get("is_complete", False)
                and audit.get("has_base_stats", False)
                and audit.get("has_attributes", False)
                and audit.get("has_enhancements", False)
                and audit.get("is_legible", False)
                and not missing_list
            )
            record = {
                "pilot": pilot,
                "ign": ign,
                "division": div,
                "party": party,
                "class": cls,
                "mode": th["mode"].upper(),
                "thread_name": th["thread_name"],
                "thread_id": th["thread_id"],
                "images_count": len(th.get("downloaded_files", [])),
                "is_complete": is_comp,
                "has_base_stats": audit.get("has_base_stats", False),
                "has_attributes": audit.get("has_attributes", False),
                "has_enhancements": audit.get("has_enhancements", False),
                "is_legible": audit.get("is_legible", False),
                "missing_items": missing_list,
                "quality_notes": audit.get("quality_notes", ""),
                "extracted_stats": ext_stats
            }
            if is_comp:
                submitted_complete.append(record)
            else:
                submitted_incomplete.append(record)

    never_submitted = []
    all_roster_members = {}
    for low, info in elite_map.items():
        all_roster_members[low] = {**info, "class": db_members.get(low, {}).get("class", "Unknown")}
    for low, info in sub_map.items():
        all_roster_members[low] = {**info, "class": db_members.get(low, {}).get("class", "Unknown")}

    for low, info in all_roster_members.items():
        if low not in pilots_opened_threads:
            never_submitted.append({
                "pilot": info["pilot"],
                "division": info["division"],
                "party": info["party"],
                "class": info["class"]
            })

    def div_sort_key(item):
        div_order = {"Elite": 0, "Sub": 1}
        return (div_order.get(item.get("division", "Sub"), 2), item.get("party", ""), item.get("pilot", ""))

    clicked_no_screens.sort(key=div_sort_key)
    submitted_incomplete.sort(key=div_sort_key)
    submitted_complete.sort(key=div_sort_key)
    never_submitted.sort(key=div_sort_key)

    # Save Master JSON
    out_audit_json = os.path.join(base_dir, "submission_audit_report_2026-09-19.json")
    with open(out_audit_json, "w", encoding="utf-8") as f:
        json.dump({
            "summary": {
                "total_threads_harvested": len(threads),
                "submitted_complete_count": len(submitted_complete),
                "submitted_incomplete_count": len(submitted_incomplete),
                "clicked_no_screens_count": len(clicked_no_screens),
                "never_submitted_count": len(never_submitted)
            },
            "submitted_complete": submitted_complete,
            "submitted_incomplete": submitted_incomplete,
            "clicked_no_screens": clicked_no_screens,
            "never_submitted": never_submitted
        }, f, indent=2, ensure_ascii=False)

    # Save Master Markdown Report
    out_audit_md = os.path.join(base_dir, "submission_audit_report_2026-09-19.md")
    with open(out_audit_md, "w", encoding="utf-8") as f:
        f.write("# Guild League Attendance & Progress Submission Audit Report\n\n")
        f.write(f"**Generated Date:** 2026-09-19  \n")
        f.write(f"**Total Harvested Threads:** {len(threads)}  \n")
        f.write(f"**Total Active Lineup Slots:** {len(all_roster_members)} (Elite: {len(elite_map)}, Sub: {len(sub_map)})  \n\n")
        
        f.write("## Executive Summary\n\n")
        f.write("| Category | Elite | Sub | Total |\n")
        f.write("| :--- | :---: | :---: | :---: |\n")
        
        def count_div(items, div):
            return sum(1 for x in items if x.get("division") == div)
            
        c_el, c_sub = count_div(submitted_complete, "Elite"), count_div(submitted_complete, "Sub")
        inc_el, inc_sub = count_div(submitted_incomplete, "Elite"), count_div(submitted_incomplete, "Sub")
        btn_el, btn_sub = count_div(clicked_no_screens, "Elite"), count_div(clicked_no_screens, "Sub")
        nev_el, nev_sub = count_div(never_submitted, "Elite"), count_div(never_submitted, "Sub")
        
        f.write(f"| **1. Clicked Button, 0 Screenshots (Threads)** | {btn_el} | {btn_sub} | **{btn_el + btn_sub}** |\n")
        f.write(f"| **2. Submitted, Incomplete Requirements (Threads)** | {inc_el} | {inc_sub} | **{inc_el + inc_sub}** |\n")
        f.write(f"| **3. Never Submitted Entry (Members)** | {nev_el} | {nev_sub} | **{nev_el + nev_sub}** |\n")
        f.write(f"| **4. Submitted, Fully Complete (Threads)** | {c_el} | {c_sub} | **{c_el + c_sub}** |\n")
        f.write(f"| **Total Harvested Threads** | **{c_el + inc_el + btn_el}** | **{c_sub + inc_sub + btn_sub}** | **{len(threads)}** |\n")
        f.write(f"| **Total Official Lineup Slots** | **{len(elite_map)}** | **{len(sub_map)}** | **{len(all_roster_members)}** |\n\n")
        
        f.write("---\n\n")
        
        # Section 1
        f.write("## 1. Clicked Button / Thread Opened, but ZERO Screenshots Sent\n\n")
        f.write("> Members who clicked the interaction button and opened a private thread in `#dps-submissions` or `#util-submissions`, but uploaded no screenshots.\n\n")
        for div in ["Elite", "Sub"]:
            div_items = [x for x in clicked_no_screens if x.get("division") == div]
            f.write(f"### {div} Division ({len(div_items)} members)\n\n")
            if not div_items:
                f.write("*None*\n\n")
                continue
            f.write("| Pilot / IGN | Party | Class | Mode | Thread Name | Notes |\n")
            f.write("| :--- | :--- | :--- | :---: | :--- | :--- |\n")
            for x in div_items:
                f.write(f"| **{x['pilot']}** | {x['party']} | {x['class']} | {x['mode']} | `{x['thread_name']}` | {x['user_notes']} |\n")
            f.write("\n")
            
        f.write("---\n\n")
        
        # Section 2
        f.write("## 2. Submitted Screenshots, but INCOMPLETE Requirements\n\n")
        f.write("> Members who submitted screenshots, but are missing one or more mandatory requirements (Base Stats, Detailed Attributes, Equipment Enhancements) or whose screenshots are illegible/cropped.\n\n")
        for div in ["Elite", "Sub"]:
            div_items = [x for x in submitted_incomplete if x.get("division") == div]
            f.write(f"### {div} Division ({len(div_items)} members)\n\n")
            if not div_items:
                f.write("*None*\n\n")
                continue
            f.write("| Pilot / IGN | Party | Class | Mode | Images | Missing Requirements | Quality / Audit Notes |\n")
            f.write("| :--- | :--- | :--- | :---: | :---: | :--- | :--- |\n")
            for x in div_items:
                missing_str = ", ".join(x['missing_items']) if x['missing_items'] else "None"
                f.write(f"| **{x['pilot']}** | {x['party']} | {x['class']} | {x['mode']} | {x['images_count']} | **{missing_str}** | {x['quality_notes']} |\n")
            f.write("\n")
            
        f.write("---\n\n")
        
        # Section 3
        f.write("## 3. NEVER Submitted Entry\n\n")
        f.write("> Active Guild League roster members from the Master Sheet (`GL` / `DB`) who never opened a submission thread in either channel.\n\n")
        for div in ["Elite", "Sub"]:
            div_items = [x for x in never_submitted if x.get("division") == div]
            f.write(f"### {div} Division ({len(div_items)} members)\n\n")
            if not div_items:
                f.write("*None*\n\n")
                continue
            f.write("| # | Pilot / IGN | Party | Class |\n")
            f.write("| :---: | :--- | :--- | :--- |\n")
            for idx, x in enumerate(div_items, 1):
                f.write(f"| {idx} | **{x['pilot']}** | {x['party']} | {x['class']} |\n")
            f.write("\n")
            
        f.write("---\n\n")
        
        # Section 4
        def _fmt_pct_val(val) -> str:
            if val is None:
                return "-"
            s = str(val).strip()
            if not s:
                return "-"
            if s.lower() in ("-", "n/a", "na", "none", "null", "unknown", "not visible", "not provided"):
                return s
            # Strip duplicate % signs and preserve trailing annotations like '29.20% (PDMG)'
            s = re.sub(r"%+", "%", s)
            if "%" in s:
                return s
            return f"{s}%"

        f.write("## 4. Submitted, FULLY COMPLETE\n\n")
        f.write("> Members who fulfilled all submission requirements with verified Base Stats, Detailed Attributes, and Enhancements.\n\n")
        for div in ["Elite", "Sub"]:
            div_items = [x for x in submitted_complete if x.get("division") == div]
            f.write(f"### {div} Division ({len(div_items)} members)\n\n")
            if not div_items:
                f.write("*None*\n\n")
                continue
            f.write("| Pilot / IGN | Party | Class | Mode | HP | ATK/MATK | DEF/MDEF | Ignore% | DMG/MDMG% | Enhancements (Lv. 40-75) | Refinements (+X) |\n")
            f.write("| :--- | :--- | :--- | :---: | :--- | :--- | :--- | :--- | :--- | :--- | :--- |\n")
            for x in div_items:
                s = x.get('extracted_stats', {})
                hp = s.get('hp', 'N/A')
                atk = f"{s.get('atk', '-')}/{s.get('matk', '-')}"
                defn = f"{s.get('def', '-')}/{s.get('mdef', '-')}"
                ign = f"D:{_fmt_pct_val(s.get('ignore_def', '-'))} / M:{_fmt_pct_val(s.get('ignore_mdef', '-'))}"
                dmg = f"P:{_fmt_pct_val(s.get('dmg_bonus', '-'))} / M:{_fmt_pct_val(s.get('mdmg_bonus', '-'))}"
                enh = f"W:{s.get('weapon_enhance', '-')}, A:{s.get('armor_enhance', '-')}, Acc:{s.get('acc_enhance', '-')}"
                ref = f"W:{s.get('weapon_refine', '-')}, A:{s.get('armor_refine', '-')}, Acc:{s.get('acc_refine', '-')}"
                f.write(f"| **{x['pilot']}** | {x['party']} | {x['class']} | {x['mode']} | {hp} | {atk} | {defn} | {ign} | {dmg} | {enh} | {ref} |\n")
            f.write("\n")

    print("\n" + "=" * 60)
    print("AUDIT SUMMARY")
    print("=" * 60)
    print(f"Total Active Lineup Members:           {len(all_roster_members)}")
    print(f"1. Clicked Button, ZERO Screenshots:   {len(clicked_no_screens)}")
    print(f"2. Submitted, INCOMPLETE Requirements: {len(submitted_incomplete)}")
    print(f"3. NEVER Submitted Entry:              {len(never_submitted)}")
    print(f"4. Submitted, FULLY COMPLETE:          {len(submitted_complete)}")
    print(f"Saved Markdown Report:                 {out_audit_md}")
    print("=" * 60)

if __name__ == "__main__":
    main()

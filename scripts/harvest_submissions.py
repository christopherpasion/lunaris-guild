import os
import sys
import json
import time
import asyncio
import re
import discord
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
import services.sheets as ss

load_dotenv()

DPS_CHANNEL_ID = 1549759188325113897
UTIL_CHANNEL_ID = 1549759285418917968
TARGET_CHANNELS = [DPS_CHANNEL_ID, UTIL_CHANNEL_ID]

intents = discord.Intents.default()
intents.guilds = True
intents.messages = True
intents.message_content = True
client = discord.Client(intents=intents)

async def harvest_all_threads():
    token = os.getenv("DISCORD_BOT_TOKEN") or getattr(config, "DISCORD_BOT_TOKEN", None)
    await client.login(token)
    guild = await client.fetch_guild(config.GUILD_ID)
    print(f"\nConnected to guild: {guild.name} ({guild.id})", flush=True)
    
    base_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "submissions")
    screenshots_dir = os.path.join(base_dir, "screenshots")
    os.makedirs(screenshots_dir, exist_ok=True)
    
    # Collect all threads in target channels (active + archived)
    all_active = await guild.active_threads()
    target_threads = [th for th in all_active if th.parent_id in TARGET_CHANNELS]
    
    for cid in TARGET_CHANNELS:
        try:
            ch = await client.fetch_channel(cid)
            async for th in ch.archived_threads(private=True, limit=None):
                if not any(t.id == th.id for t in target_threads):
                    target_threads.append(th)
        except Exception as e:
            pass
            
    total_threads = len(target_threads)
    print(f"Total submission threads to inspect: {total_threads}\n", flush=True)
    
    harvest_records = []
    
    for idx, th in enumerate(target_threads, start=1):
        t_start = time.time()
        pct = (idx / total_threads) * 100.0
        mode = "dps" if th.parent_id == DPS_CHANNEL_ID or th.name.startswith("dps-") else "util"
        ign = th.name.split("-", 1)[1].strip() if "-" in th.name else th.name.strip()
        clean_ign = ss.clean_pilot_name(ign).strip()
        
        print(f"[{idx:3d}/{total_threads}] ({pct:5.1f}%) #{th.name:<25} ({clean_ign:<15}, {mode.upper()})...", end="", flush=True)
        
        user_messages = []
        user_attachments = []
        owner_id = None
        
        try:
            async for msg in th.history(limit=50, oldest_first=True):
                if not msg.author.bot:
                    if owner_id is None:
                        owner_id = msg.author.id
                    user_messages.append({
                        "id": msg.id,
                        "author": str(msg.author),
                        "author_id": msg.author.id,
                        "content": msg.content,
                        "created_at": msg.created_at.isoformat()
                    })
                    for att in msg.attachments:
                        fname = att.filename.lower()
                        if any(fname.endswith(ext) for ext in ('.png', '.jpg', '.jpeg', '.webp', '.bmp')):
                            user_attachments.append(att)
        except Exception:
            pass
            
        downloaded_files = []
        if user_attachments:
            safe_ign = re.sub(r'[<>:"/\\|?*]', '_', clean_ign)
            thread_folder = os.path.join(screenshots_dir, f"{mode}_{safe_ign}_{th.id}")
            os.makedirs(thread_folder, exist_ok=True)
            
            async def download_one(att, a_idx):
                ext = os.path.splitext(att.filename)[1] or ".png"
                local_fname = f"screen_{a_idx:02d}{ext}"
                local_path = os.path.join(thread_folder, local_fname)
                if os.path.exists(local_path) and os.path.getsize(local_path) > 0:
                    return local_path
                try:
                    await asyncio.wait_for(att.save(local_path), timeout=4.0)
                    if os.path.exists(local_path) and os.path.getsize(local_path) > 0:
                        return local_path
                except Exception:
                    pass
                return None

            results = await asyncio.gather(*[download_one(att, i) for i, att in enumerate(user_attachments, start=1)])
            downloaded_files = [r for r in results if r]
                    
        has_screenshots = len(downloaded_files) > 0
        record = {
            "thread_id": th.id,
            "thread_name": th.name,
            "parent_id": th.parent_id,
            "mode": mode,
            "ign": clean_ign,
            "owner_id": owner_id,
            "is_archived": th.archived,
            "user_messages_count": len(user_messages),
            "attachments_count": len(user_attachments),
            "downloaded_files": downloaded_files,
            "has_screenshots": has_screenshots,
            "user_text_notes": [m["content"] for m in user_messages if m["content"].strip()]
        }
        harvest_records.append(record)
        
        elapsed = time.time() - t_start
        status_tag = f"✅ {len(downloaded_files)} images ({elapsed:.1f}s)" if has_screenshots else f"❌ 0 images ({elapsed:.1f}s)"
        print(f" -> {status_tag}", flush=True)
        
    out_json = os.path.join(base_dir, "harvested_threads.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(harvest_records, f, indent=2, ensure_ascii=False)
        
    with_screens = len([r for r in harvest_records if r["has_screenshots"]])
    zero_screens = len([r for r in harvest_records if not r["has_screenshots"]])
    
    print("\n" + "=" * 60, flush=True)
    print("HARVESTING 100% COMPLETE", flush=True)
    print("=" * 60, flush=True)
    print(f"Total Threads Inspected:         {len(harvest_records)}", flush=True)
    print(f"Threads WITH Screenshots:        {with_screens}", flush=True)
    print(f"Threads with ZERO Screenshots:   {zero_screens}", flush=True)
    print(f"Saved Metadata:                  {out_json}", flush=True)
    print("=" * 60 + "\n", flush=True)
    
    await client.close()

if __name__ == "__main__":
    asyncio.run(harvest_all_threads())

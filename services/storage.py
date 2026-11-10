import os
import httpx
import logging
from typing import Optional
import config

logger = logging.getLogger("StorageService")

def upload_screenshot_to_supabase(file_path: str, destination_name: str) -> Optional[str]:
    """
    Uploads a screenshot image file directly to the private Supabase Storage REST API ('gear-screenshots')
    and returns its canonical private storage object path.
    """
    if not config.SUPABASE_URL or not config.SUPABASE_KEY or "supabase.co" not in config.SUPABASE_URL:
        logger.info("Supabase credentials unconfigured; using local static storage.")
        return None

    clean_dest = destination_name.lstrip("/")
    url = f"{config.SUPABASE_URL.rstrip('/')}/storage/v1/object/gear-screenshots/{clean_dest}"
    headers = {
        "Authorization": f"Bearer {config.SUPABASE_KEY}",
        "apiKey": config.SUPABASE_KEY,
        "x-upsert": "true",
        "Content-Type": "image/webp"
    }

    try:
        with open(file_path, "rb") as f:
            file_data = f.read()

        with httpx.Client(timeout=10.0) as client:
            res = client.post(url, content=file_data, headers=headers)
            if res.status_code in (200, 201):
                logger.info(f"✅ Uploaded screenshot to private Supabase Storage: {clean_dest}")
                return clean_dest
            else:
                logger.error(f"Supabase storage REST upload failed: {res.status_code} - {res.text}")
                return None
    except Exception as e:
        logger.error(f"Failed to upload screenshot to Supabase Storage: {e}")
        return None

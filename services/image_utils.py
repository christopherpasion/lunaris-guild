import os
import logging

logger = logging.getLogger("ImageUtils")

def compress_and_convert_to_webp(input_path: str, output_path: str, max_width: int = 1920, quality: int = 85) -> bool:
    """
    Compresses an uploaded screenshot image and converts it to optimized WebP format.
    Reduces 15MB 4K PNG screenshots down to ~200KB without loss of legibility.
    """
    try:
        from PIL import Image
        with Image.open(input_path) as img:
            img = img.convert("RGB")
            
            # Resize if image exceeds max_width while preserving aspect ratio
            if img.width > max_width:
                ratio = max_width / float(img.width)
                new_height = int(float(img.height) * float(ratio))
                img = img.resize((max_width, new_height), Image.Resampling.LANCZOS)

            img.save(output_path, "WEBP", quality=quality, optimize=True)
            logger.info(f"✅ Successfully compressed image to WebP: {output_path}")
            return True
    except Exception as e:
        logger.error(f"Failed to compress image {input_path}: {e}")
        return False

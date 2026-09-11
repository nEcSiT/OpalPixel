"""
Storage Service for OpalPixel.
Supports:
1. Cloudinary — Primary Image CDN for Worker Profile Photos
2. Local Filesystem — Safe Zero-Config Fallback (app/static/uploads)
"""

import os
import uuid
from typing import Optional, Tuple
from flask import current_app
from werkzeug.utils import secure_filename


def upload_profile_image(
    file_storage, worker_id: str, old_file_id: Optional[str] = None
) -> Tuple[Optional[str], Optional[str]]:
    """
    Unified high-level helper to upload a user profile photo.
    Follows priority:
    1. Cloudinary (Cloud Image CDN)
    2. Local disk (app/static/uploads fallback)

    Returns:
        (image_url_or_path, None)
    """
    if not file_storage or not getattr(file_storage, "filename", None):
        return None, None

    filename = secure_filename(file_storage.filename)
    if not filename:
        return None, None

    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    allowed = current_app.config.get(
        "ALLOWED_IMAGE_EXTENSIONS", {"png", "jpg", "jpeg", "webp", "gif"}
    )

    if ext not in allowed:
        return None, None

    # 1. Try Cloudinary
    if current_app.config.get("CLOUDINARY_CLOUD_NAME"):
        try:
            import cloudinary.uploader

            res = cloudinary.uploader.upload(
                file_storage,
                folder="opalpixel/profiles",
                public_id=f"user_{worker_id}_{uuid.uuid4().hex[:8]}",
                overwrite=True,
                transformation=[
                    {
                        "width": 400,
                        "height": 400,
                        "crop": "fill",
                        "gravity": "face",
                    }
                ],
            )
            return res.get("secure_url"), None
        except Exception as e:
            current_app.logger.warning(
                f"Cloudinary upload failed, falling back to local: {e}"
            )

    # 2. Local filesystem fallback
    unique_name = f"{uuid.uuid4().hex}.{ext}"
    upload_folder = current_app.config.get(
        "UPLOAD_FOLDER", os.path.join(current_app.root_path, "static", "uploads")
    )
    os.makedirs(upload_folder, exist_ok=True)
    file_storage.seek(0)
    file_storage.save(os.path.join(upload_folder, unique_name))
    return f"uploads/{unique_name}", None


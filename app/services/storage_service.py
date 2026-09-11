"""
Unified Storage Service for OpalPixel.
Supports:
1. Appwrite Storage (Self-hosted or Cloud) — Primary
2. Cloudinary — Fallback CDN
3. Local Static Filesystem — Safe Zero-Config Fallback
"""

import os
import uuid
import mimetypes
from typing import Optional, Dict, Any, Tuple
from flask import current_app, has_app_context
from werkzeug.utils import secure_filename

# Appwrite SDK imports
try:
    from appwrite.client import Client
    from appwrite.services.storage import Storage
    from appwrite.input_file import InputFile
    from appwrite.permission import Permission
    from appwrite.role import Role
    from appwrite.id import ID
    APPWRITE_AVAILABLE = True
except ImportError:
    APPWRITE_AVAILABLE = False


def is_appwrite_configured(app=None) -> bool:
    """Return True if Appwrite credentials are provided in configuration."""
    if not APPWRITE_AVAILABLE:
        return False
    if app:
        cfg = app.config
    elif has_app_context():
        cfg = current_app.config
    else:
        return bool(os.environ.get("APPWRITE_PROJECT_ID") and os.environ.get("APPWRITE_API_KEY"))

    project_id = cfg.get("APPWRITE_PROJECT_ID")
    api_key = cfg.get("APPWRITE_API_KEY")
    return bool(project_id and api_key)


def get_appwrite_client(app=None) -> Optional[Any]:
    """Initialize and return an Appwrite Client instance, or None if unconfigured."""
    if not is_appwrite_configured(app):
        return None

    if app:
        cfg = app.config
    elif has_app_context():
        cfg = current_app.config
    else:
        cfg = os.environ

    endpoint = cfg.get("APPWRITE_ENDPOINT", "http://localhost/v1")
    endpoint = endpoint.rstrip("/") if endpoint else "http://localhost/v1"
    project_id = cfg.get("APPWRITE_PROJECT_ID", "")
    api_key = cfg.get("APPWRITE_API_KEY", "")

    client = Client()
    client.set_endpoint(endpoint)
    client.set_project(project_id)
    client.set_key(api_key)
    return client


def get_appwrite_storage(client=None) -> Optional[Any]:
    """Return an Appwrite Storage service instance."""
    cl = client or get_appwrite_client()
    if not cl:
        return None
    return Storage(cl)


def ensure_bucket_exists(bucket_id: Optional[str] = None, bucket_name: str = "OpalPixel Storage") -> str:
    """
    Ensure the target storage bucket exists in Appwrite.
    If it does not exist, create it with public read permissions.
    """
    storage = get_appwrite_storage()
    if not storage:
        raise RuntimeError("Appwrite is not configured.")

    target_bucket = bucket_id or current_app.config.get("APPWRITE_BUCKET_ID", "opalpixel-storage")

    try:
        storage.get_bucket(bucket_id=target_bucket)
    except Exception:
        try:
            storage.create_bucket(
                bucket_id=target_bucket,
                name=bucket_name,
                permissions=[Permission.read(Role.any())],
                file_security=False,
                allowed_file_extensions=["jpg", "png", "jpeg", "webp", "gif"],
            )
        except Exception as e:
            current_app.logger.warning(f"Could not auto-create Appwrite bucket '{target_bucket}': {e}")

    return target_bucket


def upload_file_to_appwrite(file_storage, filename: Optional[str] = None, bucket_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Upload a file (Werkzeug FileStorage or bytes) to Appwrite Storage.
    Returns a dict with file_id, url, preview_url, and download_url.
    """
    storage = get_appwrite_storage()
    if not storage:
        raise RuntimeError("Appwrite is not configured.")

    endpoint = current_app.config.get("APPWRITE_ENDPOINT", "http://localhost/v1").rstrip("/")
    project_id = current_app.config.get("APPWRITE_PROJECT_ID", "")
    target_bucket = bucket_id or current_app.config.get("APPWRITE_BUCKET_ID", "opalpixel-storage")

    # Read bytes and determine filename
    if hasattr(file_storage, "read"):
        file_bytes = file_storage.read()
        if hasattr(file_storage, "seek"):
            file_storage.seek(0)
        fname = filename or getattr(file_storage, "filename", "upload.bin")
        mime_type = getattr(file_storage, "content_type", None) or mimetypes.guess_type(fname)[0] or "application/octet-stream"
    elif isinstance(file_storage, bytes):
        file_bytes = file_storage
        fname = filename or "upload.bin"
        mime_type = mimetypes.guess_type(fname)[0] or "application/octet-stream"
    else:
        raise ValueError("Unsupported file object passed to upload_file_to_appwrite")

    input_file = InputFile.from_bytes(file_bytes, filename=fname, mime_type=mime_type)

    # Ensure bucket exists
    try:
        ensure_bucket_exists(target_bucket)
    except Exception:
        pass

    file_id = ID.unique()
    result = storage.create_file(
        bucket_id=target_bucket,
        file_id=file_id,
        file=input_file,
        permissions=[Permission.read(Role.any())],
    )

    actual_file_id = getattr(result, "id", None) or (result.get("$id") if isinstance(result, dict) else file_id)

    view_url = f"{endpoint}/storage/buckets/{target_bucket}/files/{actual_file_id}/view?project={project_id}"
    preview_url = f"{endpoint}/storage/buckets/{target_bucket}/files/{actual_file_id}/preview?project={project_id}&width=400&height=400&output=webp"
    download_url = f"{endpoint}/storage/buckets/{target_bucket}/files/{actual_file_id}/download?project={project_id}"

    return {
        "file_id": actual_file_id,
        "bucket_id": target_bucket,
        "url": view_url,
        "preview_url": preview_url,
        "download_url": download_url,
    }


def delete_file_from_appwrite(file_id: str, bucket_id: Optional[str] = None) -> bool:
    """Delete a file from Appwrite Storage."""
    storage = get_appwrite_storage()
    if not storage or not file_id:
        return False

    target_bucket = bucket_id or current_app.config.get("APPWRITE_BUCKET_ID", "opalpixel-storage")
    try:
        storage.delete_file(bucket_id=target_bucket, file_id=file_id)
        return True
    except Exception as e:
        current_app.logger.warning(f"Failed to delete Appwrite file {file_id}: {e}")
        return False


def upload_profile_image(file_storage, worker_id: str, old_file_id: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
    """
    Unified high-level helper to upload a user profile photo.
    Follows priority:
    1. Appwrite Storage (if configured)
    2. Cloudinary (fallback CDN)
    3. Local disk (app/static/uploads fallback)

    Returns:
        (image_url_or_path, appwrite_file_id_or_none)
    """
    if not file_storage or not getattr(file_storage, "filename", None):
        return None, None

    filename = secure_filename(file_storage.filename)
    if not filename:
        return None, None

    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    allowed = current_app.config.get("ALLOWED_IMAGE_EXTENSIONS", {"png", "jpg", "jpeg", "webp", "gif"})

    if ext not in allowed:
        return None, None

    # 1. Try Appwrite Storage
    if is_appwrite_configured():
        try:
            if old_file_id:
                delete_file_from_appwrite(old_file_id)

            appwrite_res = upload_file_to_appwrite(
                file_storage=file_storage,
                filename=f"profile_{worker_id}_{uuid.uuid4().hex[:6]}.{ext}",
            )
            return appwrite_res["url"], appwrite_res["file_id"]
        except Exception as e:
            current_app.logger.warning(f"Appwrite storage upload failed, falling back: {e}")

    # 2. Try Cloudinary
    if current_app.config.get("CLOUDINARY_CLOUD_NAME"):
        try:
            import cloudinary.uploader
            res = cloudinary.uploader.upload(
                file_storage,
                folder="opalpixel/profiles",
                public_id=f"user_{worker_id}_{uuid.uuid4().hex[:8]}",
                overwrite=True,
                transformation=[{"width": 400, "height": 400, "crop": "fill", "gravity": "face"}],
            )
            return res.get("secure_url"), None
        except Exception as e:
            current_app.logger.warning(f"Cloudinary upload failed, falling back to local: {e}")

    # 3. Local filesystem fallback
    unique_name = f"{uuid.uuid4().hex}.{ext}"
    upload_folder = current_app.config.get("UPLOAD_FOLDER", os.path.join(current_app.root_path, "static", "uploads"))
    os.makedirs(upload_folder, exist_ok=True)
    file_storage.seek(0)
    file_storage.save(os.path.join(upload_folder, unique_name))
    return f"uploads/{unique_name}", None

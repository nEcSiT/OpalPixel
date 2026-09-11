"""
Tests for storage service (Cloudinary and local filesystem fallback).
"""

import io
from unittest.mock import patch
from werkzeug.datastructures import FileStorage
from app.services.storage_service import upload_profile_image


def test_upload_profile_image_none_or_empty(app):
    """Passing None or an empty file storage returns (None, None)."""
    with app.app_context():
        url, fid = upload_profile_image(None, worker_id="OPL-0001")
        assert url is None
        assert fid is None

        empty_file = FileStorage(stream=io.BytesIO(b""), filename="")
        url2, fid2 = upload_profile_image(empty_file, worker_id="OPL-0001")
        assert url2 is None
        assert fid2 is None


def test_upload_profile_image_disallowed_extension(app):
    """Uploading an unsupported file extension returns None."""
    with app.app_context():
        bad_file = FileStorage(
            stream=io.BytesIO(b"malicious script"),
            filename="script.exe",
            content_type="application/octet-stream",
        )
        url, fid = upload_profile_image(bad_file, worker_id="OPL-0001")
        assert url is None
        assert fid is None


def test_upload_profile_image_local_fallback(app, tmp_path):
    """When Cloudinary is not set, saves to local static uploads folder."""
    with app.app_context():
        app.config["CLOUDINARY_CLOUD_NAME"] = ""
        app.config["UPLOAD_FOLDER"] = str(tmp_path)

        photo = FileStorage(
            stream=io.BytesIO(b"fake image bytes"),
            filename="avatar.png",
            content_type="image/png",
        )
        url, fid = upload_profile_image(photo, worker_id="OPL-0001")
        assert url is not None
        assert url.startswith("uploads/")
        assert url.endswith(".png")
        assert fid is None


def test_upload_profile_image_cloudinary_success(app):
    """When Cloudinary is configured, upload_profile_image uses Cloudinary CDN."""
    with app.app_context():
        app.config["CLOUDINARY_CLOUD_NAME"] = "test-cloud"
        app.config["CLOUDINARY_API_KEY"] = "test-key"
        app.config["CLOUDINARY_API_SECRET"] = "test-secret"

        mock_upload_result = {
            "secure_url": "https://res.cloudinary.com/test-cloud/image/upload/v123/opalpixel/profiles/user_OPL-0002.jpg",
            "public_id": "opalpixel/profiles/user_OPL-0002",
        }

        with patch("cloudinary.uploader.upload", return_value=mock_upload_result) as mock_upload:
            photo = FileStorage(
                stream=io.BytesIO(b"avatar bytes"),
                filename="worker.jpg",
                content_type="image/jpeg",
            )
            url, fid = upload_profile_image(photo, worker_id="OPL-0002")

            assert url == mock_upload_result["secure_url"]
            assert fid is None
            mock_upload.assert_called_once()


def test_upload_profile_image_cloudinary_failure_fallback_local(app, tmp_path):
    """When Cloudinary upload raises an exception, it falls back to local storage."""
    with app.app_context():
        app.config["CLOUDINARY_CLOUD_NAME"] = "test-cloud"
        app.config["UPLOAD_FOLDER"] = str(tmp_path)

        with patch("cloudinary.uploader.upload", side_effect=RuntimeError("Cloudinary network timeout")):
            photo = FileStorage(
                stream=io.BytesIO(b"avatar bytes"),
                filename="worker.png",
                content_type="image/png",
            )
            url, fid = upload_profile_image(photo, worker_id="OPL-0003")

            assert url is not None
            assert url.startswith("uploads/")
            assert url.endswith(".png")
            assert fid is None


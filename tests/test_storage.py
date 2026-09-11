"""
Tests for unified storage service (Appwrite, Cloudinary, and local filesystem fallback).
"""

import io
from unittest.mock import patch, MagicMock
from werkzeug.datastructures import FileStorage
from app.services.storage_service import (
    is_appwrite_configured,
    get_appwrite_client,
    upload_profile_image,
    upload_file_to_appwrite,
    delete_file_from_appwrite,
)


def test_is_appwrite_configured_false(app):
    """When Appwrite credentials are not set, is_appwrite_configured returns False."""
    with app.app_context():
        app.config["APPWRITE_PROJECT_ID"] = ""
        app.config["APPWRITE_API_KEY"] = ""
        assert is_appwrite_configured() is False


def test_is_appwrite_configured_true(app):
    """When Appwrite credentials are provided, is_appwrite_configured returns True."""
    with app.app_context():
        app.config["APPWRITE_PROJECT_ID"] = "test_project"
        app.config["APPWRITE_API_KEY"] = "test_key"
        assert is_appwrite_configured() is True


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
    """When neither Appwrite nor Cloudinary are set, it saves to local static uploads folder."""
    with app.app_context():
        app.config["APPWRITE_PROJECT_ID"] = ""
        app.config["APPWRITE_API_KEY"] = ""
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


def test_upload_profile_image_appwrite_success(app):
    """When Appwrite is configured, upload_profile_image uses Appwrite Storage."""
    with app.app_context():
        app.config["APPWRITE_ENDPOINT"] = "http://localhost/v1"
        app.config["APPWRITE_PROJECT_ID"] = "proj_123"
        app.config["APPWRITE_API_KEY"] = "key_abc"
        app.config["APPWRITE_BUCKET_ID"] = "opalpixel-storage"

        mock_storage = MagicMock()
        mock_file = MagicMock()
        mock_file.id = "file_xyz789"
        mock_storage.create_file.return_value = mock_file

        with patch("app.services.storage_service.get_appwrite_storage", return_value=mock_storage):
            photo = FileStorage(
                stream=io.BytesIO(b"avatar bytes"),
                filename="worker.jpg",
                content_type="image/jpeg",
            )
            url, fid = upload_profile_image(photo, worker_id="OPL-0002")

            assert fid == "file_xyz789"
            assert "http://localhost/v1/storage/buckets/opalpixel-storage/files/file_xyz789/view?project=proj_123" in url
            mock_storage.create_file.assert_called_once()


def test_upload_profile_image_deletes_old_appwrite_file(app):
    """When replacing an existing Appwrite image, the old file is deleted."""
    with app.app_context():
        app.config["APPWRITE_PROJECT_ID"] = "proj_123"
        app.config["APPWRITE_API_KEY"] = "key_abc"
        app.config["APPWRITE_BUCKET_ID"] = "opalpixel-storage"

        mock_storage = MagicMock()
        mock_file = MagicMock()
        mock_file.id = "new_file_id"
        mock_storage.create_file.return_value = mock_file

        with patch("app.services.storage_service.get_appwrite_storage", return_value=mock_storage):
            photo = FileStorage(
                stream=io.BytesIO(b"avatar bytes"),
                filename="worker.png",
                content_type="image/png",
            )
            url, fid = upload_profile_image(photo, worker_id="OPL-0003", old_file_id="old_file_123")

            assert fid == "new_file_id"
            mock_storage.delete_file.assert_called_once_with(bucket_id="opalpixel-storage", file_id="old_file_123")

#!/usr/bin/env python3
"""
Appwrite Provisioning & Diagnostics Tool for OpalPixel.
Tests the connection to self-hosted or cloud Appwrite, creates the storage bucket,
configures public read permissions for web images, and tests file uploads.
"""

import os
import sys
from dotenv import load_dotenv

# Load .env file
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

endpoint = os.environ.get("APPWRITE_ENDPOINT", "http://localhost/v1").rstrip("/")
project_id = os.environ.get("APPWRITE_PROJECT_ID", "").strip()
api_key = os.environ.get("APPWRITE_API_KEY", "").strip()
bucket_id = os.environ.get("APPWRITE_BUCKET_ID", "opalpixel-storage").strip()

print("=" * 60)
print("OpalPixel Appwrite Setup & Diagnostics")
print("=" * 60)
print(f"Endpoint  : {endpoint}")
print(f"Project ID: {project_id or '[NOT SET in .env]'}")
print(f"API Key   : {'*' * len(api_key) if api_key else '[NOT SET in .env]'}")
print(f"Bucket ID : {bucket_id}")
print("-" * 60)

if not project_id or not api_key:
    print("❌ Incomplete Appwrite Configuration!")
    print("\nPlease define the following in your OpalPixel .env file:")
    print("  APPWRITE_ENDPOINT=http://localhost/v1   # (or http://<server-ip>/v1)")
    print("  APPWRITE_PROJECT_ID=your_project_id")
    print("  APPWRITE_API_KEY=your_api_key")
    print("  APPWRITE_BUCKET_ID=opalpixel-storage")
    print("\nRefer to appwrite/README.md for self-hosting instructions.")
    sys.exit(1)

try:
    from appwrite.client import Client
    from appwrite.services.storage import Storage
    from appwrite.input_file import InputFile
    from appwrite.permission import Permission
    from appwrite.role import Role
    from appwrite.id import ID
except ImportError:
    print("❌ 'appwrite' Python library not found. Run: pip install appwrite")
    sys.exit(1)

print("\n1. Connecting to Appwrite server...")
client = Client()
client.set_endpoint(endpoint)
client.set_project(project_id)
client.set_key(api_key)
storage = Storage(client)

# Check bucket
print(f"2. Inspecting Storage Bucket '{bucket_id}'...")
bucket_exists = False
try:
    b = storage.get_bucket(bucket_id=bucket_id)
    bucket_exists = True
    print(f"   ✓ Storage Bucket '{bucket_id}' found.")
except Exception as e:
    print(f"   ℹ Bucket '{bucket_id}' not found yet ({e}). Creating it now...")

if not bucket_exists:
    try:
        storage.create_bucket(
            bucket_id=bucket_id,
            name="OpalPixel Storage",
            permissions=[Permission.read(Role.any())],
            file_security=False,
            allowed_file_extensions=["jpg", "png", "jpeg", "webp", "gif", "pdf"],
        )
        print(f"   ✓ Bucket '{bucket_id}' successfully created with public read permissions!")
    except Exception as e:
        print(f"   ❌ Failed to create bucket: {e}")
        print("   Ensure your Appwrite API Key has the 'buckets.write' scope enabled.")
        sys.exit(1)

# Upload test file
print("\n3. Testing file upload to Appwrite Storage...")
test_content = b"OpalPixel Appwrite Storage Health Check Test"
test_file = InputFile.from_bytes(test_content, filename="test_health.txt", mime_type="text/plain")

try:
    upload_res = storage.create_file(
        bucket_id=bucket_id,
        file_id=ID.unique(),
        file=test_file,
        permissions=[Permission.read(Role.any())],
    )
    fid = getattr(upload_res, "id", None) or (upload_res.get("$id") if isinstance(upload_res, dict) else str(upload_res))
    view_url = f"{endpoint}/storage/buckets/{bucket_id}/files/{fid}/view?project={project_id}"
    print(f"   ✓ Upload successful! Test File ID: {fid}")
    print(f"   ✓ View URL: {view_url}")

    # Clean up test file
    print("4. Cleaning up test file...")
    storage.delete_file(bucket_id=bucket_id, file_id=fid)
    print("   ✓ Cleaned up test file successfully.")

    print("\n" + "=" * 60)
    print("🎉 SUCCESS: Appwrite Storage is fully configured and operational!")
    print("=" * 60)

except Exception as e:
    print(f"   ❌ Test upload failed: {e}")
    print("   Ensure your Appwrite API Key has 'files.read' and 'files.write' scopes enabled.")
    sys.exit(1)

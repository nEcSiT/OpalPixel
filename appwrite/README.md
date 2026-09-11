# Self-Hosted Appwrite Setup for OpalPixel

This directory contains configuration files to run your own self-hosted Appwrite instance using Docker, integrated with OpalPixel for file and image storage.

---

## 1. Quick Start (Self-Hosted Docker)

### Step 1: Prepare the Environment
In this directory (`appwrite/`), create a `.env` file from the example:
```bash
cd appwrite
cp .env.example .env
```
Generate a random 32-character key for `_APP_OPENSSL_KEY_V1` (e.g. using `openssl rand -hex 16`).

### Step 2: Start Appwrite
```bash
docker compose up -d
```
Appwrite will be available at:
- **Local Machine:** `http://localhost`
- **Remote Server / VPS:** `http://<your-server-ip>`

---

## 2. Setting Up the OpalPixel Project in Appwrite

1. **Access the Appwrite Console:**
   Open `http://localhost` (or your server IP) in your browser and create the root Administrator account.

2. **Create Project:**
   Click **Create Project** and name it `OpalPixel`. Note down the **Project ID** from project settings.

3. **Generate API Key:**
   - In the left sidebar, navigate to **Overview** -> **API Keys** -> **Create API Key**.
   - Name: `OpalPixel Server Key`.
   - Permissions / Scopes to enable:
     - `files.read`
     - `files.write`
     - `buckets.read`
     - `buckets.write`
   - Copy the generated **Secret Key**.

4. **Initialize Storage Bucket (Automatic):**
   Run the initialization script from the OpalPixel project root:
   ```bash
   python3 init_appwrite.py
   ```
   This will automatically create the `opalpixel-storage` bucket, grant public read permissions (so photos display in browser `<img>` tags without authentication headers), and verify file uploading.

---

## 3. OpalPixel `.env` Configuration

Add the following to your root `/home/nicholas/OpalPixel/.env`:

```env
# Self-Hosted Appwrite Endpoint (use your domain or IP)
APPWRITE_ENDPOINT=http://localhost/v1
APPWRITE_PROJECT_ID=<your-project-id>
APPWRITE_API_KEY=<your-api-key>
APPWRITE_BUCKET_ID=opalpixel-storage
```

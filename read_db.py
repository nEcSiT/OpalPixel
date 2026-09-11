#!/usr/bin/env python3
"""
Inspect and read documents directly from the MongoDB database.

Usage:
    python3 read_db.py
    python3 read_db.py "mongodb+srv://<user>:<password>@cluster..."
"""

import os
import sys
import re

# Auto-activate local virtual environment if invoked via system python
_venv_python = os.path.join(os.path.dirname(os.path.abspath(__file__)), "venv", "bin", "python3")
if sys.prefix == sys.base_prefix and os.path.isfile(_venv_python) and sys.executable != _venv_python:
    os.execv(_venv_python, [_venv_python] + sys.argv)

from dotenv import load_dotenv

load_dotenv()

# Determine MongoDB URI
if len(sys.argv) > 1:
    mongodb_uri = sys.argv[1]
else:
    mongodb_uri = os.environ.get("MONGODB_URI", "mongodb://localhost:27017/opalpixel")

print("=" * 60)
print("OpalPixel MongoDB Inspector")
print("=" * 60)
masked_uri = re.sub(r":([^@]+)@", ":****@", mongodb_uri)
print(f"Target URI: {masked_uri}\n")
print("Attempting to connect...")

import mongoengine
from pymongo import MongoClient

try:
    client = MongoClient(mongodb_uri, serverSelectionTimeoutMS=5000)
    info = client.server_info()
    print(f"✓ Connected to MongoDB server (version: {info.get('version', 'unknown')})\n")
except Exception as e:
    print(f"❌ Connection error: {e}\n")
    print("Tip: To connect to MongoDB Atlas or an external instance:")
    print("  1. In .env set: MONGODB_URI=\"mongodb+srv://<username>:<password>@<cluster>.mongodb.net/opalpixel\"")
    print("  2. Or pass as argument: python3 read_db.py \"mongodb+srv://...\"\n")
    sys.exit(1)

try:
    mongoengine.disconnect()
    mongoengine.connect(host=mongodb_uri, serverSelectionTimeoutMS=5000)
except Exception as e:
    print(f"❌ MongoEngine connection error: {e}")
    sys.exit(1)

from app.models import User, Invoice, Receipt

db = client.get_default_database()
db_name = db.name if db is not None else "unknown"
print(f"Database Name: {db_name}")

print("\n--- Collections & Document Counts ---")
for col in sorted(db.list_collection_names()):
    count = db[col].count_documents({})
    print(f"  • {col:<15}: {count} records")

print("\n--- USERS ---")
users = list(User.objects())
if not users:
    print("  (No user documents found)")
else:
    for u in users:
        has_pwd = "Password Set" if u.password_hash else "No Password"
        print(f"  • [{u.worker_id}] {u.full_name} | Role: {u.role} | Position: {u.position or 'N/A'} | {has_pwd}")

print("\n--- INVOICES (Latest 10) ---")
invoices = list(Invoice.objects().order_by('-date_created'))
if not invoices:
    print("  (No invoice documents found)")
else:
    for inv in invoices[:10]:
        date_str = inv.date_created.strftime('%Y-%m-%d') if inv.date_created else 'N/A'
        print(f"  • [{inv.invoice_number or 'NO-NUM'}] {inv.client_name:<20} | Amount: ${inv.amount:,.2f} | Status: {inv.status:<8} | Date: {date_str}")
    if len(invoices) > 10:
        print(f"    ... and {len(invoices) - 10} more invoices")

print("\n--- RECEIPTS (Latest 10) ---")
receipts = list(Receipt.objects().order_by('-payment_date'))
if not receipts:
    print("  (No receipt documents found)")
else:
    for rec in receipts[:10]:
        pdate = rec.payment_date.strftime('%Y-%m-%d') if rec.payment_date else 'N/A'
        print(f"  • [{rec.receipt_number}] Amount: ${rec.amount_paid:,.2f} | Date: {pdate}")
    if len(receipts) > 10:
        print(f"    ... and {len(receipts) - 10} more receipts")

print("=" * 60)

"""
create_admin.py
---------------
Run once from the command line to bootstrap the first admin account.

Usage:
    python create_admin.py --email admin@example.com --password YourPassword123

This is needed because /api/admin/signup itself requires an admin token,
so you cannot create the very first admin through the API.
"""

import argparse
import hashlib
import base64
import datetime
import os
import sys
from dotenv import load_dotenv

load_dotenv()

# ── password hashing (same logic as api.py) ───────────────────────────────────

def _prepare_password(password: str) -> str:
    digest = hashlib.sha256(password.encode("utf-8")).digest()
    return base64.b64encode(digest).decode("ascii")

def hash_password(password: str) -> str:
    try:
        import bcrypt
    except ImportError:
        print("ERROR: bcrypt not installed. Run: pip install bcrypt")
        sys.exit(1)
    pw_bytes = _prepare_password(password).encode("utf-8")
    return bcrypt.hashpw(pw_bytes, bcrypt.gensalt()).decode("utf-8")

# ── main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Create the first admin user.")
    parser.add_argument("--email",    required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--host",     default=os.getenv("DB_HOST", "localhost"))
    parser.add_argument("--port",     default=int(os.getenv("DB_PORT", "3306")), type=int)
    parser.add_argument("--user",     default=os.getenv("DB_USER", "root"))
    parser.add_argument("--db-password", default=os.getenv("DB_PASSWORD", ""))
    parser.add_argument("--database", default=os.getenv("DB_NAME", "rag_db"))
    args = parser.parse_args()

    try:
        import mysql.connector
    except ImportError:
        print("ERROR: mysql-connector-python not installed.")
        sys.exit(1)

    conn = mysql.connector.connect(
        host=args.host, port=args.port,
        user=args.user, password=args.db_password,
        database=args.database, autocommit=True,
    )

    # Ensure is_active and role columns exist (idempotent)
    cur = conn.cursor()
    try:
        cur.execute(
            "ALTER TABLE rag_users "
            "MODIFY COLUMN role ENUM('parent','child','admin') NOT NULL DEFAULT 'parent'"
        )
    except Exception:
        pass
    try:
        cur.execute(
            "ALTER TABLE rag_users ADD COLUMN IF NOT EXISTS is_active TINYINT(1) NOT NULL DEFAULT 1"
        )
    except Exception:
        pass

    hashed = hash_password(args.password)
    try:
        cur.execute(
            "INSERT INTO rag_users (email, password_hash, created_at, role, can_upload, is_active) "
            "VALUES (%s, %s, %s, 'admin', 0, 1)",
            (args.email, hashed, datetime.datetime.now()),
        )
        print(f"✓ Admin account created: {args.email}")
    except mysql.connector.IntegrityError:
        print(f"An account with email '{args.email}' already exists.")
        # If it exists but isn't admin, offer to upgrade
        cur.execute("SELECT id, role FROM rag_users WHERE email = %s", (args.email,))
        row = cur.fetchone()
        if row and row[1] != "admin":
            answer = input(f"  Upgrade existing '{row[1]}' account to admin? [y/N] ")
            if answer.strip().lower() == "y":
                cur.execute(
                    "UPDATE rag_users SET role='admin', is_active=1 WHERE id=%s", (row[0],)
                )
                print(f"✓ Account {args.email} upgraded to admin.")
        else:
            print("  Account is already an admin. Nothing changed.")

    cur.close()
    conn.close()


if __name__ == "__main__":
    main()
"""
rbac_manager.py
---------------
Hierarchical Role-Based Access Control for the RAG application.

Roles
-----
  parent  – can create child accounts, manage their permissions, upload documents
  child   – limited by what the parent grants (can_upload flag +
             a list of accessible document refs)
  admin   – platform-level superuser; can view all users, block/unblock,
             and read usage analytics

Connection strategy
-------------------
Receives the MySQLConnectionPool from DBManager. Every method uses the
_connection() context manager to check out a dedicated connection, run its
query, and return the connection to the pool. This is thread-safe by design
and eliminates "Commands out of sync" (MySQL 2014) errors entirely.
"""

from __future__ import annotations

import datetime
from contextlib import contextmanager
from typing import Optional

try:
    from mysql.connector import Error as MySQLError
except ImportError:
    MySQLError = Exception


# ── DDL (run once via rbac_schema.sql, but idempotently re-applied here) ──────

_ALTER_USERS = """
ALTER TABLE rag_users
    ADD COLUMN role          ENUM('parent','child','admin') NOT NULL DEFAULT 'parent',
    ADD COLUMN parent_id     INT          NULL,
    ADD COLUMN can_upload    TINYINT(1)   NOT NULL DEFAULT 0,
    ADD COLUMN is_active     TINYINT(1)   NOT NULL DEFAULT 1;
"""

# Adds token_limit column — NULL means unlimited; INT > 0 = daily cap (total tokens)
_ALTER_USERS_TOKEN_LIMIT = """
ALTER TABLE rag_users
    ADD COLUMN token_limit   INT          NULL DEFAULT NULL;
"""

_ADD_FK = """
ALTER TABLE rag_users
    ADD CONSTRAINT fk_rbac_parent
    FOREIGN KEY (parent_id) REFERENCES rag_users(id)
    ON DELETE SET NULL;
"""

_CREATE_PERMISSIONS = """
CREATE TABLE IF NOT EXISTS rag_child_permissions (
    id           INT AUTO_INCREMENT PRIMARY KEY,
    child_id     INT          NOT NULL,
    document_ref VARCHAR(512) NOT NULL,
    ref_type     ENUM('document_id','tag') NOT NULL DEFAULT 'document_id',
    granted_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    granted_by   INT          NOT NULL,
    UNIQUE KEY uq_child_ref (child_id, document_ref),
    FOREIGN KEY (child_id)   REFERENCES rag_users(id) ON DELETE CASCADE,
    FOREIGN KEY (granted_by) REFERENCES rag_users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
"""

_CREATE_USAGE_LOGS = """
CREATE TABLE IF NOT EXISTS rag_usage_logs (
    id                INT          AUTO_INCREMENT PRIMARY KEY,
    user_id           INT          NOT NULL,
    tokens_prompt     INT          NOT NULL DEFAULT 0,
    tokens_completion INT          NOT NULL DEFAULT 0,
    timestamp         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES rag_users(id) ON DELETE CASCADE,
    INDEX idx_user_timestamp (user_id, timestamp)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
"""


class RBACManager:
    """
    Thin wrapper around the shared MySQL connection pool (from DBManager).
    Every public method checks out its own connection, uses it, and returns it.
    Thread-safe — no shared mutable state.
    """

    def __init__(self, pool, conn_cfg: dict = None):
        self._pool     = pool
        self._conn_cfg = conn_cfg or {}
        self._ensure_schema()

    # ── Connection helper ─────────────────────────────────────────────────────

    @contextmanager
    def _connection(self):
        """
        Check out a connection from the pool, yield it, return it on exit.
        conn.close() on a pooled connection returns it to the pool.
        """
        conn = self._pool.get_connection()
        try:
            if not conn.is_connected():
                conn.reconnect(attempts=3, delay=1)
            yield conn
        finally:
            conn.close()

    # ── Schema bootstrap ───────────────────────────────────────────────────────

    def _ensure_schema(self):
        with self._connection() as conn:
            cur = conn.cursor()
            try:
                cur.execute(_ALTER_USERS)
            except MySQLError:
                pass  # columns already exist
            try:
                cur.execute(_ADD_FK)
            except MySQLError:
                pass  # FK already exists
            try:
                cur.execute(_ALTER_USERS_TOKEN_LIMIT)
            except MySQLError:
                pass  # column already exists
            cur.execute(_CREATE_PERMISSIONS)
            cur.execute(_CREATE_USAGE_LOGS)
            cur.close()

    # ── User creation ──────────────────────────────────────────────────────────

    def create_parent_user(self, email: str, password_hash: str) -> int | None:
        """Register a brand-new parent account. Returns new user_id or None."""
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO rag_users (email, password_hash, created_at, role, can_upload, is_active) "
                    "VALUES (%s, %s, %s, 'parent', 1, 1)",
                    (email, password_hash, datetime.datetime.now()),
                )
                uid = cur.lastrowid
                cur.close()
            return uid
        except MySQLError as e:
            print(f"RBAC create_parent_user error: {e}")
            return None

    def create_child_user(self, parent_id: int, email: str, password_hash: str,
                          can_upload: bool = False) -> int | None:
        """Parent creates a child account. Returns new user_id or None."""
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO rag_users "
                    "(email, password_hash, created_at, role, parent_id, can_upload, is_active) "
                    "VALUES (%s, %s, %s, 'child', %s, %s, 1)",
                    (email, password_hash, datetime.datetime.now(),
                     parent_id, int(can_upload)),
                )
                uid = cur.lastrowid
                cur.close()
            return uid
        except MySQLError as e:
            print(f"RBAC create_child_user error: {e}")
            return None

    def create_admin_user(self, email: str, password_hash: str) -> int | None:
        """Create a platform-level admin account. Returns new user_id or None."""
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO rag_users (email, password_hash, created_at, role, can_upload, is_active) "
                    "VALUES (%s, %s, %s, 'admin', 0, 1)",
                    (email, password_hash, datetime.datetime.now()),
                )
                uid = cur.lastrowid
                cur.close()
            return uid
        except MySQLError as e:
            print(f"RBAC create_admin_user error: {e}")
            return None

    # ── User lookup ────────────────────────────────────────────────────────────

    def get_user(self, user_id: int) -> dict | None:
        with self._connection() as conn:
            cur = conn.cursor(dictionary=True)
            cur.execute(
                "SELECT id, email, role, parent_id, can_upload, is_active "
                "FROM rag_users WHERE id = %s",
                (user_id,),
            )
            row = cur.fetchone()
            cur.close()
        return row

    def get_user_by_email(self, email: str) -> dict | None:
        with self._connection() as conn:
            cur = conn.cursor(dictionary=True)
            cur.execute(
                "SELECT id, email, password_hash, role, parent_id, can_upload, is_active "
                "FROM rag_users WHERE email = %s",
                (email,),
            )
            row = cur.fetchone()
            cur.close()
        return row

    def list_children(self, parent_id: int) -> list[dict]:
        """Return all child accounts belonging to this parent."""
        with self._connection() as conn:
            cur = conn.cursor(dictionary=True)
            cur.execute(
                "SELECT id, email, can_upload, is_active, created_at FROM rag_users "
                "WHERE parent_id = %s AND role = 'child'",
                (parent_id,),
            )
            rows = cur.fetchall()
            cur.close()
        return rows

    # ── Admin: user management ─────────────────────────────────────────────────

    def admin_list_users(self) -> list[dict]:
        """Return all non-admin users. Used by the admin dashboard."""
        with self._connection() as conn:
            cur = conn.cursor(dictionary=True)
            cur.execute(
                "SELECT id, email, role, is_active, token_limit, created_at "
                "FROM rag_users WHERE role != 'admin' ORDER BY created_at DESC"
            )
            rows = cur.fetchall()
            cur.close()
        return rows

    def admin_set_token_limit(self, user_id: int, token_limit) -> bool:
        """
        Set or clear a daily token cap for a non-admin user.
        token_limit=None removes the cap (unlimited).
        token_limit=int > 0 sets the daily cap.
        Returns True on success.
        """
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE rag_users SET token_limit = %s "
                "WHERE id = %s AND role != 'admin'",
                (token_limit, user_id),
            )
            affected = cur.rowcount
            cur.close()
        return affected > 0

    def get_user_tokens_today(self, user_id: int) -> int:
        """Return total tokens (prompt + completion) used by a user in the last 24 hours."""
        since = datetime.datetime.now() - datetime.timedelta(hours=24)
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT COALESCE(SUM(tokens_prompt + tokens_completion), 0) "
                "FROM rag_usage_logs WHERE user_id = %s AND timestamp >= %s",
                (user_id, since),
            )
            row = cur.fetchone()
            cur.close()
        return int(row[0]) if row else 0

    def check_token_limit(self, user: dict, tokens_needed: int = 1) -> tuple[bool, int, int]:
        """
        Check whether the user has remaining daily token quota.
        Returns (allowed: bool, used_today: int, limit: int).
        limit=0 means unlimited.
        """
        limit = user.get("token_limit") or 0
        if not limit:
            return True, 0, 0   # unlimited
        used = self.get_user_tokens_today(user["id"])
        allowed = (used + tokens_needed) <= limit
        return allowed, used, limit

    def admin_set_active(self, user_id: int, is_active: bool) -> bool:
        """Block or unblock a non-admin user. Returns True on success."""
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE rag_users SET is_active = %s "
                "WHERE id = %s AND role != 'admin'",
                (int(is_active), user_id),
            )
            affected = cur.rowcount
            cur.close()
        return affected > 0

    def admin_edit_user(self, user_id: int, role: str = None,
                        password_hash: str = None) -> bool:
        """Update a non-admin user's role and/or password. Returns True on success."""
        if not role and not password_hash:
            return True
        parts, params = [], []
        if role:
            parts.append("role = %s")
            params.append(role)
        if password_hash:
            parts.append("password_hash = %s")
            params.append(password_hash)
        params.append(user_id)
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                f"UPDATE rag_users SET {', '.join(parts)} "
                f"WHERE id = %s AND role != 'admin'",
                params,
            )
            affected = cur.rowcount
            cur.close()
        return affected > 0

    # ── Admin: usage stats ─────────────────────────────────────────────────────

    def log_usage(self, user_id: int, tokens_prompt: int, tokens_completion: int):
        """Write one row to rag_usage_logs after each RAG query."""
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO rag_usage_logs "
                    "(user_id, tokens_prompt, tokens_completion, timestamp) "
                    "VALUES (%s, %s, %s, %s)",
                    (user_id, tokens_prompt, tokens_completion,
                     datetime.datetime.now()),
                )
                cur.close()
        except MySQLError as e:
            print(f"RBAC log_usage error: {e}")

    def admin_usage_stats(self, days: int = 30) -> list[dict]:
        """Return per-user token totals for the last `days` days."""
        since = datetime.datetime.now() - datetime.timedelta(days=days)
        with self._connection() as conn:
            cur = conn.cursor(dictionary=True)
            cur.execute(
                """
                SELECT
                    u.id                        AS user_id,
                    u.email,
                    u.is_active,
                    u.token_limit,
                    COALESCE(SUM(l.tokens_prompt), 0)       AS total_prompt,
                    COALESCE(SUM(l.tokens_completion), 0)   AS total_completion,
                    COALESCE(SUM(l.tokens_prompt + l.tokens_completion), 0) AS total_tokens,
                    COUNT(l.id)                 AS query_count
                FROM rag_users u
                LEFT JOIN rag_usage_logs l
                       ON l.user_id = u.id AND l.timestamp >= %s
                WHERE u.role != 'admin'
                GROUP BY u.id, u.email, u.is_active, u.token_limit
                ORDER BY total_tokens DESC
                """,
                (since,),
            )
            rows = cur.fetchall()
            cur.close()
        return rows

    # ── Permission management ──────────────────────────────────────────────────

    def _assert_is_parent_of(self, parent_id: int, child_id: int):
        """Raises ValueError if parent_id is not the direct parent of child_id."""
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT 1 FROM rag_users WHERE id=%s AND parent_id=%s AND role='child'",
                (child_id, parent_id),
            )
            row = cur.fetchone()
            cur.close()
        if not row:
            raise ValueError(f"User {parent_id} is not the parent of child {child_id}.")

    def set_can_upload(self, parent_id: int, child_id: int, can_upload: bool):
        """Toggle whether a child may upload documents."""
        self._assert_is_parent_of(parent_id, child_id)
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE rag_users SET can_upload=%s WHERE id=%s",
                (int(can_upload), child_id),
            )
            cur.close()

    def grant_document_access(self, parent_id: int, child_id: int,
                               document_ref: str, ref_type: str = "document_id"):
        if ref_type not in ("document_id", "tag"):
            raise ValueError("ref_type must be 'document_id' or 'tag'")
        self._assert_is_parent_of(parent_id, child_id)
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT IGNORE INTO rag_child_permissions "
                "(child_id, document_ref, ref_type, granted_by) VALUES (%s, %s, %s, %s)",
                (child_id, document_ref, ref_type, parent_id),
            )
            cur.close()

    def revoke_document_access(self, parent_id: int, child_id: int, document_ref: str):
        self._assert_is_parent_of(parent_id, child_id)
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "DELETE FROM rag_child_permissions WHERE child_id=%s AND document_ref=%s",
                (child_id, document_ref),
            )
            cur.close()

    def set_accessible_documents(self, parent_id: int, child_id: int,
                                  document_refs: list[dict]):
        """Replace ALL permissions for a child in one operation."""
        self._assert_is_parent_of(parent_id, child_id)
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "DELETE FROM rag_child_permissions WHERE child_id=%s", (child_id,)
            )
            for item in document_refs:
                ref  = item.get("ref", "").strip()
                kind = item.get("type", "document_id")
                if ref and kind in ("document_id", "tag"):
                    cur.execute(
                        "INSERT INTO rag_child_permissions "
                        "(child_id, document_ref, ref_type, granted_by) VALUES (%s,%s,%s,%s)",
                        (child_id, ref, kind, parent_id),
                    )
            cur.close()

    def get_permissions(self, child_id: int) -> dict:
        """Return the full permission record for a child user."""
        with self._connection() as conn:
            cur = conn.cursor(dictionary=True)
            cur.execute(
                "SELECT can_upload FROM rag_users WHERE id=%s AND role='child'",
                (child_id,),
            )
            row = cur.fetchone()
            cur.close()

        if not row:
            return {"can_upload": False, "document_ids": [], "tags": []}

        with self._connection() as conn:
            cur = conn.cursor(dictionary=True)
            cur.execute(
                "SELECT document_ref, ref_type FROM rag_child_permissions WHERE child_id=%s",
                (child_id,),
            )
            rows = cur.fetchall()
            cur.close()

        doc_ids = [r["document_ref"] for r in rows if r["ref_type"] == "document_id"]
        tags    = [r["document_ref"] for r in rows if r["ref_type"] == "tag"]
        return {
            "can_upload":   bool(row["can_upload"]),
            "document_ids": doc_ids,
            "tags":         tags,
        }

    # ── Authorization checks ───────────────────────────────────────────────────

    def can_upload(self, user: dict) -> bool:
        if user["role"] == "parent":
            return True
        return bool(user.get("can_upload", False))

    def get_chroma_filter(self, user: dict) -> dict | None:
        """Build the ChromaDB `where` filter for this user's RAG query."""
        if user["role"] == "parent":
            return {"user_id": user["email"]}

        # Child path
        perms = self.get_permissions(user["id"])
        conditions = []

        for doc_id in perms["document_ids"]:
            conditions.append({"doc_id": {"$eq": doc_id}})
        for tag in perms["tags"]:
            conditions.append({"tag": {"$eq": tag}})

        parent_row   = self.get_user(user["parent_id"])
        parent_email = parent_row["email"] if parent_row else ""
        child_email  = user["email"]

        if conditions:
            doc_condition  = conditions[0] if len(conditions) == 1 else {"$or": conditions}
            parent_granted = {"$and": [{"owner_id": {"$eq": parent_email}}, doc_condition]}
        else:
            parent_granted = None

        child_own = {"owner_id": {"$eq": child_email}} if child_email else None
        active_conditions = [c for c in [child_own, parent_granted] if c is not None]

        if not active_conditions:
            return {"user_id": {"$eq": "__NO_ACCESS__"}}
        if len(active_conditions) == 1:
            return active_conditions[0]
        return {"$or": active_conditions}
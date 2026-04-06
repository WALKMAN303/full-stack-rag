"""
rbac_manager.py
---------------
Hierarchical Role-Based Access Control for the RAG application.

Roles
-----
  parent  – can create child accounts, manage their permissions, upload documents
  child   – limited by what the parent grants (can_upload flag +
             a list of accessible document refs)

Key design decisions
---------------------
* Parents are just regular users with role='parent'.
* A child's accessible_document_ids is stored in rag_child_permissions.
* A child can only see documents whose Chroma metadata matches their
  permitted refs — either an exact document_id or a tag string.
* All mutations check that the acting user is the child's direct parent.
"""

from __future__ import annotations

import datetime
from typing import Optional

try:
    from mysql.connector import Error as MySQLError
except ImportError:
    MySQLError = Exception


# ── DDL (run once via rbac_schema.sql, but idempotently re-applied here) ──────

_ALTER_USERS = """
ALTER TABLE rag_users
    ADD COLUMN IF NOT EXISTS role          ENUM('parent','child') NOT NULL DEFAULT 'parent',
    ADD COLUMN IF NOT EXISTS parent_id     INT          NULL,
    ADD COLUMN IF NOT EXISTS can_upload    TINYINT(1)   NOT NULL DEFAULT 0;
"""

_ADD_FK = """
ALTER TABLE rag_users
    ADD CONSTRAINT fk_rbac_parent
    FOREIGN KEY IF NOT EXISTS (parent_id) REFERENCES rag_users(id)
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


class RBACManager:
    """
    Thin wrapper around the shared MySQL connection (from DBManager._conn).
    Instantiated once inside DBManager — never creates its own connection.
    """

    def __init__(self, conn):
        self._conn = conn
        self._ensure_schema()

    # ── Schema bootstrap ───────────────────────────────────────────────────────

    def _ensure_schema(self):
        cur = self._conn.cursor()
        try:
            cur.execute(_ALTER_USERS)
        except MySQLError:
            pass  # columns already exist
        try:
            cur.execute(_ADD_FK)
        except MySQLError:
            pass  # FK already exists
        cur.execute(_CREATE_PERMISSIONS)
        cur.close()

    # ── User creation ──────────────────────────────────────────────────────────

    def create_parent_user(self, email: str, password_hash: str) -> int | None:
        """Register a brand-new parent account. Returns new user_id or None."""
        cur = self._conn.cursor()
        try:
            cur.execute(
                "INSERT INTO rag_users (email, password_hash, created_at, role, can_upload) "
                "VALUES (%s, %s, %s, 'parent', 1)",
                (email, password_hash, datetime.datetime.now()),
            )
            uid = cur.lastrowid
            cur.close()
            return uid
        except MySQLError as e:
            cur.close()
            print(f"RBAC create_parent_user error: {e}")
            return None

    def create_child_user(
        self,
        parent_id: int,
        email: str,
        password_hash: str,
        can_upload: bool = False,
    ) -> int | None:
        """
        Parent creates a child account.
        Returns new user_id or None on failure / duplicate email.
        """
        cur = self._conn.cursor()
        try:
            cur.execute(
                "INSERT INTO rag_users "
                "(email, password_hash, created_at, role, parent_id, can_upload) "
                "VALUES (%s, %s, %s, 'child', %s, %s)",
                (email, password_hash, datetime.datetime.now(), parent_id, int(can_upload)),
            )
            uid = cur.lastrowid
            cur.close()
            return uid
        except MySQLError as e:
            cur.close()
            print(f"RBAC create_child_user error: {e}")
            return None

    # ── User lookup ────────────────────────────────────────────────────────────

    def get_user(self, user_id: int) -> dict | None:
        cur = self._conn.cursor(dictionary=True)
        cur.execute(
            "SELECT id, email, role, parent_id, can_upload FROM rag_users WHERE id = %s",
            (user_id,),
        )
        row = cur.fetchone()
        cur.close()
        return row

    def get_user_by_email(self, email: str) -> dict | None:
        cur = self._conn.cursor(dictionary=True)
        cur.execute(
            "SELECT id, email, password_hash, role, parent_id, can_upload "
            "FROM rag_users WHERE email = %s",
            (email,),
        )
        row = cur.fetchone()
        cur.close()
        return row

    def list_children(self, parent_id: int) -> list[dict]:
        """Return all child accounts belonging to this parent."""
        cur = self._conn.cursor(dictionary=True)
        cur.execute(
            "SELECT id, email, can_upload, created_at FROM rag_users "
            "WHERE parent_id = %s AND role = 'child'",
            (parent_id,),
        )
        rows = cur.fetchall()
        cur.close()
        return rows

    # ── Permission management ──────────────────────────────────────────────────

    def _assert_is_parent_of(self, parent_id: int, child_id: int):
        """Raises ValueError if parent_id is not the direct parent of child_id."""
        cur = self._conn.cursor()
        cur.execute(
            "SELECT 1 FROM rag_users WHERE id=%s AND parent_id=%s AND role='child'",
            (child_id, parent_id),
        )
        row = cur.fetchone()
        cur.close()
        if not row:
            raise ValueError(
                f"User {parent_id} is not the parent of child {child_id}."
            )

    def set_can_upload(self, parent_id: int, child_id: int, can_upload: bool):
        """Toggle whether a child may upload documents."""
        self._assert_is_parent_of(parent_id, child_id)
        cur = self._conn.cursor()
        cur.execute(
            "UPDATE rag_users SET can_upload=%s WHERE id=%s",
            (int(can_upload), child_id),
        )
        cur.close()

    def grant_document_access(
        self,
        parent_id: int,
        child_id: int,
        document_ref: str,
        ref_type: str = "document_id",
    ):
        """
        Grant a child access to a specific document or tag.
        ref_type: 'document_id' | 'tag'
        """
        if ref_type not in ("document_id", "tag"):
            raise ValueError("ref_type must be 'document_id' or 'tag'")
        self._assert_is_parent_of(parent_id, child_id)
        cur = self._conn.cursor()
        cur.execute(
            "INSERT IGNORE INTO rag_child_permissions "
            "(child_id, document_ref, ref_type, granted_by) VALUES (%s, %s, %s, %s)",
            (child_id, document_ref, ref_type, parent_id),
        )
        cur.close()

    def revoke_document_access(
        self, parent_id: int, child_id: int, document_ref: str
    ):
        """Remove a specific permission row."""
        self._assert_is_parent_of(parent_id, child_id)
        cur = self._conn.cursor()
        cur.execute(
            "DELETE FROM rag_child_permissions WHERE child_id=%s AND document_ref=%s",
            (child_id, document_ref),
        )
        cur.close()

    def set_accessible_documents(
        self,
        parent_id: int,
        child_id: int,
        document_refs: list[dict],
    ):
        """
        Replace ALL permissions for a child in one operation.

        document_refs: [{"ref": "<id-or-tag>", "type": "document_id"|"tag"}, ...]
        """
        self._assert_is_parent_of(parent_id, child_id)
        cur = self._conn.cursor()
        # wipe existing
        cur.execute(
            "DELETE FROM rag_child_permissions WHERE child_id=%s", (child_id,)
        )
        # re-insert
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
        """
        Return the full permission record for a child user:
        {
          "can_upload": bool,
          "document_ids": ["id1", "id2", ...],
          "tags":         ["finance", ...]
        }
        """
        # fetch can_upload
        cur = self._conn.cursor(dictionary=True)
        cur.execute(
            "SELECT can_upload FROM rag_users WHERE id=%s AND role='child'",
            (child_id,),
        )
        row = cur.fetchone()
        cur.close()
        if not row:
            return {"can_upload": False, "document_ids": [], "tags": []}

        # fetch permission rows
        cur = self._conn.cursor(dictionary=True)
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
        """
        Parents can always upload.
        Children can upload only if their can_upload flag is True.
        """
        if user["role"] == "parent":
            return True
        return bool(user.get("can_upload", False))

    def get_chroma_filter(self, user: dict) -> dict | None:
        """
        Build the ChromaDB `where` filter for this user's RAG query.

        Parent  → filter by their own user_id (sees only their documents).
        Child   → filter by the union of permitted document_ids and/or tags,
                  restricted to documents owned by their parent.

        Returns a ChromaDB-compatible `where` dict, or None if the child has
        no permissions (which means the query should return nothing).
        """
        if user["role"] == "parent":
            # Parents see all documents tagged with their own email / user_id
            return {"user_id": user["email"]}

        # Child path
        perms = self.get_permissions(user["id"])

        # Build the $or conditions for ChromaDB
        conditions = []

        # Explicit document_id matches
        for doc_id in perms["document_ids"]:
            conditions.append({"doc_id": {"$eq": doc_id}})

        # Tag matches
        for tag in perms["tags"]:
            conditions.append({"tag": {"$eq": tag}})

        # All accessible documents must also belong to the parent.
        # owner_id is stored as the parent's EMAIL string (set in rag_pipeline.add_document),
        # NOT their integer ID — so we must look up the parent's email here.
        parent_row = self.get_user(user["parent_id"])
        parent_email = parent_row["email"] if parent_row else ""

        # Child may also have uploaded their own documents (can_upload=True).
        # Those chunks have owner_id == child's own email, so include them too.
        child_email = user["email"]

        # Build the parent-granted document condition
        if conditions:
            if len(conditions) == 1:
                doc_condition = conditions[0]
            else:
                doc_condition = {"$or": conditions}
            parent_granted = {"$and": [{"owner_id": {"$eq": parent_email}}, doc_condition]}
        else:
            parent_granted = None

        # Child's own uploads condition (always included if child has an email)
        child_own = {"owner_id": {"$eq": child_email}} if child_email else None

        # Combine: child's own uploads OR parent-granted documents
        active_conditions = [c for c in [child_own, parent_granted] if c is not None]

        if not active_conditions:
            # No permissions at all → return a sentinel that matches nothing
            return {"user_id": {"$eq": "__NO_ACCESS__"}}

        if len(active_conditions) == 1:
            return active_conditions[0]

        return {"$or": active_conditions}
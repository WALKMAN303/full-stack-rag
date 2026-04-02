"""
db_manager.py
-------------
Handles MySQL persistence for RAG token usage.

Tables created automatically on first run:
  - rag_sessions   : one row per session (aggregated totals updated at end)
  - rag_query_logs : one row per query (detailed per-query stats)
"""

from __future__ import annotations
import datetime

# RBAC — imported lazily to avoid circular issues if rbac_manager imports db_manager
_rbac_manager_module = None
def _get_rbac_cls():
    global _rbac_manager_module
    if _rbac_manager_module is None:
        import rbac_manager as _rbac_manager_module
    return _rbac_manager_module.RBACManager

try:
    import mysql.connector
    from mysql.connector import Error as MySQLError
    _MYSQL_AVAILABLE = True
except ImportError:
    _MYSQL_AVAILABLE = False
    MySQLError = Exception


# ── DDL ───────────────────────────────────────────────────────────────────────

_CREATE_USERS = """
CREATE TABLE IF NOT EXISTS rag_users (
    id            INT AUTO_INCREMENT PRIMARY KEY,
    email         VARCHAR(255) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    created_at    DATETIME     NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
"""

_CREATE_SESSIONS = """
CREATE TABLE IF NOT EXISTS rag_sessions (
    id                      INT AUTO_INCREMENT PRIMARY KEY,
    started_at              DATETIME     NOT NULL,
    ended_at                DATETIME,
    model_name              VARCHAR(100) NOT NULL,
    token_backend           VARCHAR(50),
    query_count             INT          DEFAULT 0,
    total_prompt_tokens     INT          DEFAULT 0,
    total_completion_tokens INT          DEFAULT 0,
    total_tokens            INT          DEFAULT 0
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
"""

_CREATE_QUERY_LOGS = """
CREATE TABLE IF NOT EXISTS rag_query_logs (
    id                INT AUTO_INCREMENT PRIMARY KEY,
    session_id        INT          NOT NULL,
    query_id          INT          NOT NULL,
    asked_at          DATETIME     NOT NULL,
    question          TEXT,
    answer            TEXT,
    prompt_tokens     INT          NOT NULL,
    completion_tokens INT          NOT NULL,
    total_tokens      INT          NOT NULL,
    elapsed_sec       FLOAT,
    retrieval_hit     TINYINT(1)   DEFAULT 0,
    sources           VARCHAR(500),
    FOREIGN KEY (session_id) REFERENCES rag_sessions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
"""


class DBManager:
    """
    MySQL wrapper for RAG usage persistence.
    Safe to use even if MySQL is unavailable — all methods no-op with a warning.
    """

    def __init__(
        self,
        host: str     = "localhost",
        port: int     = 3306,
        user: str     = "root",
        password: str = "",
        database: str = "rag_db",
    ):
        self._conn      = None
        self._available = False
        self.rbac       = None   # RBACManager — set after successful connect

        if not _MYSQL_AVAILABLE:
            print("Warning: mysql-connector-python not installed — DB logging disabled.")
            print("         Run: pip install mysql-connector-python")
            return

        try:
            # Step 1: connect without selecting a DB so we can create it if missing
            tmp = mysql.connector.connect(
                host=host, port=port, user=user, password=password
            )
            cur = tmp.cursor()
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{database}` "
                f"CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
            )
            tmp.commit()
            cur.close()
            tmp.close()

            # Step 2: connect to the target database
            self._conn = mysql.connector.connect(
                host=host,
                port=port,
                user=user,
                password=password,
                database=database,
                autocommit=True,
            )
            self._ensure_tables()
            self._available = True
            # ── RBAC ──────────────────────────────────────────────────────────
            self.rbac = _get_rbac_cls()(self._conn)
            print(f"MySQL connected -> {database}@{host}:{port}")

        except MySQLError as e:
            print(f"Warning: MySQL connection failed: {e}")
            print("         Token usage will still be tracked in memory.")

    # ── Table setup ───────────────────────────────────────────────────────────

    def _ensure_tables(self):
        cur = self._conn.cursor()
        cur.execute(_CREATE_USERS)
        cur.execute(_CREATE_SESSIONS)
        cur.execute(_CREATE_QUERY_LOGS)
        cur.close()

    # ── Authentication ────────────────────────────────────────────────────────

    def create_user(self, email: str, password_hash: str) -> int | None:
        """
        Insert a new PARENT user.
        Delegates to RBACManager so the role column is set correctly.
        Returns user_id or None if failed/duplicate.
        """
        if not self._available:
            return None
        try:
            return self.rbac.create_parent_user(email, password_hash)
        except Exception as e:
            print(f"DBManager create_user error: {e}")
            return None

    def get_user_by_email(self, email: str) -> dict | None:
        """Fetch user record by email (includes role, parent_id, can_upload)."""
        if not self._available:
            return None
        try:
            return self.rbac.get_user_by_email(email)
        except Exception as e:
            print(f"DBManager get_user_by_email error: {e}")
            return None

    # ── Session lifecycle ─────────────────────────────────────────────────────

    def start_session(
        self,
        model_name: str    = "llama3.2",
        token_backend: str = "tiktoken",
    ):
        """Insert a new session row. Returns its integer ID, or None if unavailable."""
        if not self._available:
            return None
        try:
            cur = self._conn.cursor()
            cur.execute(
                "INSERT INTO rag_sessions (started_at, model_name, token_backend) "
                "VALUES (%s, %s, %s)",
                (datetime.datetime.now(), model_name, token_backend),
            )
            session_id = cur.lastrowid
            cur.close()
            print(f"DB session started — session_id: {session_id}")
            return session_id
        except MySQLError as e:
            print(f"Warning: DB start_session error: {e}")
            return None

    def close_session(
        self,
        session_id,
        total_prompt: int,
        total_completion: int,
        total_tokens: int,
        query_count: int,
    ):
        """Update the session row with final aggregated totals."""
        if not self._available or session_id is None:
            return
        try:
            cur = self._conn.cursor()
            cur.execute(
                """UPDATE rag_sessions
                   SET ended_at=%s,
                       query_count=%s,
                       total_prompt_tokens=%s,
                       total_completion_tokens=%s,
                       total_tokens=%s
                   WHERE id=%s""",
                (
                    datetime.datetime.now(),
                    query_count,
                    total_prompt,
                    total_completion,
                    total_tokens,
                    session_id,
                ),
            )
            cur.close()
            print(f"DB session closed — total tokens saved: {total_tokens}")
        except MySQLError as e:
            print(f"Warning: DB close_session error: {e}")

    # ── Per-query logging ─────────────────────────────────────────────────────

    def log_query(
        self,
        session_id,
        query_id: int,
        question: str,
        answer: str,
        prompt_tokens: int,
        completion_tokens: int,
        elapsed_sec: float,
        retrieval_hit: bool,
        sources: list,
    ):
        """Insert one detailed row into rag_query_logs."""
        if not self._available or session_id is None:
            return
        try:
            cur = self._conn.cursor()
            cur.execute(
                """INSERT INTO rag_query_logs
                   (session_id, query_id, asked_at, question, answer,
                    prompt_tokens, completion_tokens, total_tokens,
                    elapsed_sec, retrieval_hit, sources)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    session_id,
                    query_id,
                    datetime.datetime.now(),
                    question[:2000],
                    answer[:4000],
                    prompt_tokens,
                    completion_tokens,
                    prompt_tokens + completion_tokens,
                    elapsed_sec,
                    int(retrieval_hit),
                    ", ".join(sources)[:500],
                ),
            )
            cur.close()
            print(f"DB saved — query #{query_id} | "
                  f"prompt: {prompt_tokens} | "
                  f"completion: {completion_tokens} | "
                  f"total: {prompt_tokens + completion_tokens}")
        except MySQLError as e:
            print(f"Warning: DB log_query error: {e}")

    # ── Cleanup ────────────────────────────────────────────────────────────────

    def close(self):
        if self._conn and self._conn.is_connected():
            self._conn.close()
            print("MySQL connection closed.")

    @property
    def is_available(self) -> bool:
        return self._available
from fastapi import FastAPI, HTTPException, UploadFile, File, Depends, Security, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr
from typing import Optional, List
import os
import json
import shutil
import jwt
import datetime
import passlib
import bcrypt

from rag_pipeline   import RAGPipeline
from agent_pipeline import AgentPipeline
from thread_manager import ThreadManager

app = FastAPI(title="RAG Backend System")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Global singletons ──────────────────────────────────────────────────────────
try:
    rag          = RAGPipeline()
    agent_runner = AgentPipeline(rag_pipeline=rag)
except Exception as e:
    print(f"Error initializing pipeline: {e}")
    rag          = None
    agent_runner = None

threads = ThreadManager(memory_turns=5)

# ── Pydantic models ────────────────────────────────────────────────────────────

class QueryRequest(BaseModel):
    question:  str
    thread_id: str

class AuthRequest(BaseModel):
    email: EmailStr
    password: str

# ── Authentication ─────────────────────────────────────────────────────────────

security = HTTPBearer()
# pwd_context removed in favor of direct bcrypt usage
SECRET_KEY = os.environ.get("JWT_SECRET", "super-secret-default-key-1234")
ALGORITHM = "HS256"

def _prepare_password(password: str) -> str:
    """
    Safely prepare a password for bcrypt.

    bcrypt hard-limits input to 72 bytes. Naively slicing UTF-8 bytes can
    corrupt multi-byte characters AND silently equates any two passwords that
    share the same first 72 bytes (a security flaw).

    Fix: SHA-256 hash the password first, then base64-encode the digest.
    Result is always 44 ASCII chars — well within the 72-byte limit — and
    every distinct password maps to a unique digest.
    """
    import hashlib, base64
    digest = hashlib.sha256(password.encode("utf-8")).digest()
    return base64.b64encode(digest).decode("ascii")

def hash_password(password: str) -> str:
    pw_bytes = _prepare_password(password).encode("utf-8")
    return bcrypt.hashpw(pw_bytes, bcrypt.gensalt()).decode("utf-8")

def verify_password(password: str, hashed: str) -> bool:
    pw_bytes = _prepare_password(password).encode("utf-8")
    hashed_bytes = hashed.encode("utf-8")
    return bcrypt.checkpw(pw_bytes, hashed_bytes)

def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    """
    Decode JWT and return the full user record (id, email, role, parent_id, can_upload).
    Raises 401 on invalid/expired token or if user no longer exists.
    """
    try:
        payload = jwt.decode(credentials.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        email = payload.get("sub")
        if email is None:
            raise HTTPException(status_code=401, detail="Invalid token payload")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    if not rag or not rag.db:
        raise HTTPException(status_code=500, detail="Database not ready")

    user = rag.db.rbac.get_user_by_email(email)
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    # Blocked users are rejected at the gate — every protected route uses this dependency
    if not user.get("is_active", True):
        raise HTTPException(status_code=403, detail="Account is blocked. Contact an administrator.")
    return user


def _enforce_token_limit(user: dict):
    """
    Raise HTTP 429 if the user has a daily token limit and has exhausted it.
    Called at the start of every chat endpoint before any LLM work begins.
    """
    if not rag or not rag.db or not rag.db.rbac:
        return
    if not user.get("id"):
        return
    allowed, used, limit = rag.db.rbac.check_token_limit(user)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Daily token limit reached ({used:,} / {limit:,} tokens used). "
                   f"Your quota resets in 24 hours.",
        )


def require_parent(user: dict = Depends(get_current_user)) -> dict:
    """Dependency that rejects non-parent users."""
    if user["role"] != "parent":
        raise HTTPException(status_code=403, detail="Parent account required.")
    return user

@app.post("/api/auth/signup")
def signup(body: AuthRequest):
    print(f">>> SIGNUP called: {body.email}")
    if not rag or not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready")
    hashed_pw = hash_password(body.password)
    # Public signup always creates a parent account
    user_id = rag.db.rbac.create_parent_user(body.email, hashed_pw)
    if not user_id:
        raise HTTPException(status_code=400, detail="User already exists or DB error")
    return {"message": "Parent account created successfully"}

@app.post("/api/auth/login")
def login(body: AuthRequest):
    print(f">>> LOGIN called: {body.email}")
    if not rag or not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready")
    user = rag.db.rbac.get_user_by_email(body.email)
    if not user or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    # Reject blocked users immediately
    if not user.get("is_active", True):
        raise HTTPException(status_code=403, detail="Account is blocked. Contact an administrator.")

    expires = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=24)
    token = jwt.encode({"sub": str(user["email"]), "exp": expires}, SECRET_KEY, algorithm=ALGORITHM)
    return {
        "access_token": token,
        "token_type":   "bearer",
        "user_id":      user["email"],
        "role":         user["role"],
        "can_upload":   bool(user.get("can_upload", False)),
    }

class CreateThreadRequest(BaseModel):
    title: Optional[str] = None

class RenameThreadRequest(BaseModel):
    title: str

# ── Thread endpoints ───────────────────────────────────────────────────────────

@app.get("/api/threads")
def list_threads(user: dict = Depends(get_current_user)):
    return {"threads": threads.list_threads(user["email"])}

@app.post("/api/threads")
def create_thread(body: CreateThreadRequest, user: dict = Depends(get_current_user)):
    thread = threads.create_thread(user_id=user["email"], title=body.title)
    return thread.to_dict()

@app.delete("/api/threads/{thread_id}")
def delete_thread(thread_id: str, user: dict = Depends(get_current_user)):
    uid = user["email"]
    if len(threads.list_threads(uid)) <= 1:
        raise HTTPException(status_code=400, detail="Cannot delete the last thread.")
    if not threads.delete_thread(uid, thread_id):
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"message": "Thread deleted."}

@app.patch("/api/threads/{thread_id}")
def rename_thread(thread_id: str, body: RenameThreadRequest, user: dict = Depends(get_current_user)):
    uid = user["email"]
    if not body.title.strip():
        raise HTTPException(status_code=400, detail="Title cannot be empty.")
    if not threads.rename_thread(uid, thread_id, body.title.strip()):
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"message": "Thread renamed."}

@app.get("/api/threads/{thread_id}/messages")
def get_thread_messages(thread_id: str, user: dict = Depends(get_current_user)):
    uid = user["email"]
    thread = threads.get_thread(uid, thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"messages": threads.get_messages(uid, thread_id)}

# ── Standard chat endpoint ─────────────────────────────────────────────────────

@app.post("/api/chat")
def chat_endpoint(request: QueryRequest, user: dict = Depends(get_current_user)):
    if rag is None:
        raise HTTPException(status_code=500, detail="RAG system not initialized.")
    if not request.question or not request.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

    _enforce_token_limit(user)

    uid    = user["email"]
    thread = threads.get_thread(uid, request.thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")

    question = request.question.strip()

    # Build RBAC-aware ChromaDB filter
    chroma_filter = rag.db.rbac.get_chroma_filter(user) if rag.db and rag.db.rbac else None

    try:
        original_memory = rag.memory
        rag.memory      = thread.memory

        result = rag.query(question, user_id=uid, verbose=False, chroma_filter=chroma_filter)

        rag.memory = original_memory

        u      = result["token_usage"]
        record = rag.tracker.record(
            prompt_tokens     = u["prompt_tokens"],
            completion_tokens = u["completion_tokens"],
        )
        rag.db.log_query(
            session_id        = rag.session_id,
            query_id          = record.query_id,
            question          = result["question"],
            answer            = result["answer"],
            prompt_tokens     = u["prompt_tokens"],
            completion_tokens = u["completion_tokens"],
            elapsed_sec       = result["elapsed_sec"],
            retrieval_hit     = result["retrieval_hit"],
            sources           = result["sources"],
        )

        # ── Per-user usage log (admin dashboard reads rag_usage_logs) ─────────
        if rag.db.rbac and user.get("id"):
            rag.db.rbac.log_usage(
                user_id           = user["id"],
                tokens_prompt     = u["prompt_tokens"],
                tokens_completion = u["completion_tokens"],
            )

        thread.add_message("user", question)
        thread.add_message("assistant", result["answer"],
            sources=result["sources"], token_usage=u,
            elapsed_sec=result["elapsed_sec"])

        if len(thread.messages) == 2:
            thread.title = question[:40] + ("..." if len(question) > 40 else "")

        return {**result, "thread_id": request.thread_id, "mode": "standard"}

    except Exception as e:
        rag.memory = original_memory
        raise HTTPException(status_code=500, detail=str(e))

# ── Agent chat endpoint ────────────────────────────────────────────────────────

@app.post("/api/chat/agent")
def agent_chat_endpoint(request: QueryRequest, user: dict = Depends(get_current_user)):
    if agent_runner is None:
        raise HTTPException(status_code=500, detail="Agent pipeline not initialized.")
    if not request.question or not request.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

    _enforce_token_limit(user)

    uid    = user["email"]
    thread = threads.get_thread(uid, request.thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")

    question      = request.question.strip()
    chroma_filter = rag.db.rbac.get_chroma_filter(user) if rag.db and rag.db.rbac else None

    try:
        result = agent_runner.run(question=question, user_id=uid, memory=thread.memory,
                                  chroma_filter=chroma_filter)

        u      = result["token_usage"]
        record = rag.tracker.record(
            prompt_tokens     = u["prompt_tokens"],
            completion_tokens = u["completion_tokens"],
        )
        rag.db.log_query(
            session_id        = rag.session_id,
            query_id          = record.query_id,
            question          = result["question"],
            answer            = result["answer"],
            prompt_tokens     = u["prompt_tokens"],
            completion_tokens = u["completion_tokens"],
            elapsed_sec       = result["elapsed_sec"],
            retrieval_hit     = result["retrieval_hit"],
            sources           = result["sources"],
        )

        # ── Per-user usage log (admin dashboard reads rag_usage_logs) ─────────
        if rag.db.rbac and user.get("id"):
            rag.db.rbac.log_usage(
                user_id           = user["id"],
                tokens_prompt     = u["prompt_tokens"],
                tokens_completion = u["completion_tokens"],
            )

        thread.add_message("user", question)
        thread.add_message(
            "assistant",
            result["answer"],
            sources          = result["sources"],
            token_usage      = u,
            elapsed_sec      = result["elapsed_sec"],
        )
        if thread.messages:
            thread.messages[-1].agent_trail = result.get("agent_trail")
            thread.messages[-1].mode = "agent"

        if len(thread.messages) == 2:
            thread.title = question[:40] + ("..." if len(question) > 40 else "")

        return {**result, "thread_id": request.thread_id}

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ── Streaming chat endpoints ───────────────────────────────────────────────────

@app.post("/api/chat/stream")
def chat_stream_endpoint(request: QueryRequest, user: dict = Depends(get_current_user)):
    """Standard RAG with token-by-token streaming (NDJSON)."""
    if rag is None:
        raise HTTPException(status_code=500, detail="RAG system not initialized.")
    if not request.question or not request.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

    _enforce_token_limit(user)

    uid    = user["email"]
    thread = threads.get_thread(uid, request.thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")

    question      = request.question.strip()
    chroma_filter = rag.db.rbac.get_chroma_filter(user) if rag.db and rag.db.rbac else None

    def generate():
        try:
            full_answer = ""
            meta = None
            for line in rag.query_stream(question, user_id=uid, memory=thread.memory,
                                         chroma_filter=chroma_filter):
                data = json.loads(line)
                if data["type"] == "metadata":
                    meta = data
                else:
                    yield line
            if meta:
                u = meta["token_usage"]
                record = rag.tracker.record(
                    prompt_tokens=u["prompt_tokens"],
                    completion_tokens=u["completion_tokens"],
                )
                rag.db.log_query(
                    session_id=rag.session_id,
                    query_id=record.query_id,
                    question=meta["question"],
                    answer=meta["answer"],
                    prompt_tokens=u["prompt_tokens"],
                    completion_tokens=u["completion_tokens"],
                    elapsed_sec=meta["elapsed_sec"],
                    retrieval_hit=meta["retrieval_hit"],
                    sources=meta["sources"],
                )
                # ── Per-user usage log (admin dashboard reads rag_usage_logs) ─
                if rag.db.rbac and user.get("id"):
                    rag.db.rbac.log_usage(
                        user_id           = user["id"],
                        tokens_prompt     = u["prompt_tokens"],
                        tokens_completion = u["completion_tokens"],
                    )
                thread.add_message("user", question)
                thread.add_message("assistant", meta["answer"],
                    sources=meta["sources"], token_usage=u,
                    elapsed_sec=meta["elapsed_sec"])
                if len(thread.messages) == 2:
                    thread.title = question[:40] + ("..." if len(question) > 40 else "")
                meta["thread_id"] = request.thread_id
                meta["mode"] = "standard"
                yield json.dumps(meta) + "\n"
        except Exception as e:
            yield json.dumps({"type": "error", "detail": str(e)}) + "\n"

    return StreamingResponse(generate(), media_type="application/x-ndjson")


@app.post("/api/chat/agent/stream")
def agent_chat_stream_endpoint(request: QueryRequest, user: dict = Depends(get_current_user)):
    """Two-agent RAG with token-by-token streaming (NDJSON)."""
    if agent_runner is None:
        raise HTTPException(status_code=500, detail="Agent pipeline not initialized.")
    if not request.question or not request.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

    _enforce_token_limit(user)

    uid    = user["email"]
    thread = threads.get_thread(uid, request.thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")

    question      = request.question.strip()
    chroma_filter = rag.db.rbac.get_chroma_filter(user) if rag.db and rag.db.rbac else None

    def generate():
        try:
            meta = None
            for line in agent_runner.run_stream(question, user_id=uid, memory=thread.memory,
                                                chroma_filter=chroma_filter):
                data = json.loads(line)
                if data["type"] == "metadata":
                    meta = data
                else:
                    yield line
            if meta:
                u = meta["token_usage"]
                record = rag.tracker.record(
                    prompt_tokens=u["prompt_tokens"],
                    completion_tokens=u["completion_tokens"],
                )
                rag.db.log_query(
                    session_id=rag.session_id,
                    query_id=record.query_id,
                    question=meta["question"],
                    answer=meta["answer"],
                    prompt_tokens=u["prompt_tokens"],
                    completion_tokens=u["completion_tokens"],
                    elapsed_sec=meta["elapsed_sec"],
                    retrieval_hit=meta["retrieval_hit"],
                    sources=meta["sources"],
                )
                # ── Per-user usage log (admin dashboard reads rag_usage_logs) ─
                if rag.db.rbac and user.get("id"):
                    rag.db.rbac.log_usage(
                        user_id           = user["id"],
                        tokens_prompt     = u["prompt_tokens"],
                        tokens_completion = u["completion_tokens"],
                    )
                thread.add_message("user", question)
                thread.add_message("assistant", meta["answer"],
                    sources=meta["sources"], token_usage=u,
                    elapsed_sec=meta["elapsed_sec"])
                if thread.messages:
                    thread.messages[-1].agent_trail = meta.get("agent_trail")
                    thread.messages[-1].mode = "agent"
                if len(thread.messages) == 2:
                    thread.title = question[:40] + ("..." if len(question) > 40 else "")
                meta["thread_id"] = request.thread_id
                meta["mode"] = "agent"   # BUG FIX: was missing; standard stream had it, agent stream did not
                yield json.dumps(meta) + "\n"
        except Exception as e:
            yield json.dumps({"type": "error", "detail": str(e)}) + "\n"

    return StreamingResponse(generate(), media_type="application/x-ndjson")


# ── History / memory ───────────────────────────────────────────────────────────

@app.get("/api/history")
def get_history(thread_id: Optional[str] = None, user: dict = Depends(get_current_user)):
    uid = user["email"]
    if rag is None:
        return {"history": []}
    if thread_id:
        memory = threads.get_memory(uid, thread_id)
        if not memory:
            return {"history": []}
        return {"history": [
            {"question": t.question, "answer": t.answer}
            for t in memory._history
        ]}
    all_t = threads.list_threads(uid)
    if not all_t:
        return {"history": []}
    memory = threads.get_memory(uid, all_t[0]["id"])
    return {"history": [
        {"question": t.question, "answer": t.answer}
        for t in (memory._history if memory else [])
    ]}

@app.delete("/api/history")
def clear_history(thread_id: Optional[str] = None, user: dict = Depends(get_current_user)):
    uid = user["email"]
    if rag is None:
        return {"message": "RAG not initialized"}
    if thread_id:
        memory = threads.get_memory(uid, thread_id)
        if memory:
            memory.clear()
    return {"message": "Conversation memory cleared."}

# ── Tokens ─────────────────────────────────────────────────────────────────────

@app.get("/api/tokens")
def get_tokens():
    if rag is None:
        return {}
    return {
        "total_prompt":     rag.tracker.total_prompt_tokens,
        "total_completion": rag.tracker.total_completion_tokens,
        "total_tokens":     rag.tracker.total_tokens,
        "query_count":      rag.tracker.query_count,
        "session_id":       rag.session_id,
        "avg_tokens":       round(rag.tracker.average_tokens_per_query(), 1),
    }

# ── Sources ─────────────────────────────────────────────────────────────────────

@app.get("/api/sources")
def get_sources(user: dict = Depends(get_current_user)):
    uid = user["email"]

    if user["role"] == "parent":
        # Parents see their own uploaded files
        docs_dir = os.path.join(".", "documents", uid)
        if not os.path.exists(docs_dir):
            return {"sources": []}
        files = [
            f for f in os.listdir(docs_dir)
            if os.path.isfile(os.path.join(docs_dir, f))
            and not f.startswith(".")
            and f.lower().endswith((".txt", ".pdf"))
        ]
        return {"sources": files}

    # Child path — combine:
    #   1. Files the child uploaded themselves (in their own folder)
    #   2. Files the parent has explicitly granted access to (from parent's folder)
    if not rag or not rag.db or not rag.db.rbac:
        return {"sources": []}

    sources_list = []

    # 1. Child's own uploaded files
    child_docs_dir = os.path.join(".", "documents", uid)
    if os.path.exists(child_docs_dir):
        for f in os.listdir(child_docs_dir):
            if (os.path.isfile(os.path.join(child_docs_dir, f))
                    and not f.startswith(".")
                    and f.lower().endswith((".txt", ".pdf"))):
                sources_list.append(f)

    # 2. Parent-granted documents (verified to exist in parent's folder)
    perms = rag.db.rbac.get_permissions(user["id"])
    allocated = perms.get("document_ids", [])

    if allocated:
        parent_row = rag.db.rbac.get_user(user["parent_id"])
        if parent_row:
            parent_docs_dir = os.path.join(".", "documents", parent_row["email"])
            for filename in allocated:
                if (os.path.isfile(os.path.join(parent_docs_dir, filename))
                        and filename not in sources_list):
                    sources_list.append(filename)

    return {"sources": sources_list}

@app.post("/api/sources")
async def upload_source(file: UploadFile = File(...), user: dict = Depends(get_current_user)):
    if rag is None:
        raise HTTPException(status_code=500, detail="RAG system not initialized.")

    # ── RBAC upload guard ──────────────────────────────────────────────────────
    if rag.db and rag.db.rbac and not rag.db.rbac.can_upload(user):
        raise HTTPException(
            status_code=403,
            detail="You do not have permission to upload documents. "
                   "Ask your parent account to enable uploads for your account.",
        )

    if not file.filename.lower().endswith((".txt", ".pdf")):
        raise HTTPException(status_code=400, detail="Only .txt and .pdf files are supported.")
    file.file.seek(0, 2)
    file_size = file.file.tell()
    file.file.seek(0)
    if file_size > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large. Max 10MB.")

    uid      = user["email"]
    docs_dir = os.path.join(".", "documents", uid)
    os.makedirs(docs_dir, exist_ok=True)
    file_path = os.path.join(docs_dir, file.filename)
    try:
        with open(file_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
        rag.add_document(file_path, user_id=uid)
        agent_runner.agent1.vectorstore = rag.vectorstore
        return {"filename": file.filename, "message": "Uploaded and ingested successfully."}
    except Exception as e:
        if os.path.exists(file_path):
            os.remove(file_path)
        raise HTTPException(status_code=500, detail=str(e))

@app.delete("/api/sources/{filename}")
def delete_source(filename: str, user: dict = Depends(get_current_user)):
    if rag is None:
        raise HTTPException(status_code=500, detail="RAG system not initialized.")
    if ".." in filename or "/" in filename or "\\" in filename:
        raise HTTPException(status_code=400, detail="Invalid filename.")
    try:
        rag.remove_document(filename, user_id=user["email"])
        if agent_runner is not None:
            agent_runner.agent1.vectorstore = rag.vectorstore
        return {"message": f"Deleted {filename} successfully."}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="File not found.")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ══════════════════════════════════════════════════════════════════════════════
# PARENT DASHBOARD — RBAC management endpoints
# All routes require an authenticated parent account.
# ══════════════════════════════════════════════════════════════════════════════

class CreateChildRequest(BaseModel):
    email:      EmailStr
    password:   str
    can_upload: bool = False

class DocumentRef(BaseModel):
    ref:  str                    # filename / doc_id / tag string
    type: str = "document_id"   # "document_id" | "tag"

class UpdateChildPermissionsRequest(BaseModel):
    can_upload:     Optional[bool]           = None
    document_refs:  Optional[List[DocumentRef]] = None   # replaces ALL permissions when provided


@app.post("/api/parent/children", status_code=201)
def create_child(body: CreateChildRequest, parent: dict = Depends(require_parent)):
    """Parent creates a new child account under themselves."""
    if not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready")
    hashed_pw = hash_password(body.password)
    child_id  = rag.db.rbac.create_child_user(
        parent_id  = parent["id"],
        email      = body.email,
        password_hash = hashed_pw,
        can_upload = body.can_upload,
    )
    if not child_id:
        raise HTTPException(status_code=400, detail="Email already taken or DB error.")
    return {"child_id": child_id, "email": body.email, "can_upload": body.can_upload}


@app.get("/api/parent/children")
def list_children(parent: dict = Depends(require_parent)):
    """List all child accounts owned by this parent."""
    if not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready")
    children = rag.db.rbac.list_children(parent["id"])
    # Attach permission summary to each child
    result = []
    for child in children:
        perms = rag.db.rbac.get_permissions(child["id"])
        result.append({**child, "permissions": perms})
    return {"children": result}


@app.get("/api/parent/children/{child_id}/permissions")
def get_child_permissions(child_id: int, parent: dict = Depends(require_parent)):
    """Fetch all permissions for a specific child."""
    if not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready")
    try:
        rag.db.rbac._assert_is_parent_of(parent["id"], child_id)
    except ValueError as e:
        raise HTTPException(status_code=403, detail=str(e))
    return rag.db.rbac.get_permissions(child_id)


@app.patch("/api/parent/children/{child_id}/permissions")
def update_child_permissions(
    child_id: int,
    body: UpdateChildPermissionsRequest,
    parent: dict = Depends(require_parent),
):
    """
    Update a child's permissions. Two independent operations can happen in one call:

    1. Toggle can_upload by providing `can_upload: true/false`
    2. Replace the full list of accessible documents by providing `document_refs`

    Example body:
    {
        "can_upload": true,
        "document_refs": [
            {"ref": "report_2024.pdf", "type": "document_id"},
            {"ref": "finance",         "type": "tag"}
        ]
    }
    """
    if not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready")

    try:
        if body.can_upload is not None:
            rag.db.rbac.set_can_upload(parent["id"], child_id, body.can_upload)

        if body.document_refs is not None:
            refs = [{"ref": r.ref, "type": r.type} for r in body.document_refs]
            rag.db.rbac.set_accessible_documents(parent["id"], child_id, refs)

    except ValueError as e:
        raise HTTPException(status_code=403, detail=str(e))

    return {"message": "Permissions updated.", "permissions": rag.db.rbac.get_permissions(child_id)}


@app.post("/api/parent/children/{child_id}/permissions/grant")
def grant_document(
    child_id: int,
    body: DocumentRef,
    parent: dict = Depends(require_parent),
):
    """Grant access to a single document or tag without touching other permissions."""
    if not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready")
    try:
        rag.db.rbac.grant_document_access(parent["id"], child_id, body.ref, body.type)
    except ValueError as e:
        raise HTTPException(status_code=403, detail=str(e))
    return {"message": f"Granted '{body.ref}' to child {child_id}."}


@app.delete("/api/parent/children/{child_id}/permissions/{document_ref:path}")
def revoke_document(
    child_id: int,
    document_ref: str,
    parent: dict = Depends(require_parent),
):
    """Revoke a single document/tag permission from a child."""
    if not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready")
    try:
        rag.db.rbac.revoke_document_access(parent["id"], child_id, document_ref)
    except ValueError as e:
        raise HTTPException(status_code=403, detail=str(e))
    return {"message": f"Revoked '{document_ref}' from child {child_id}."}


# ══════════════════════════════════════════════════════════════════════════════
# WEBSOCKET CHAT ENDPOINTS
#
# WebSockets vs HTTP Streaming (NDJSON):
#
#   HTTP Streaming (/api/chat/stream, /api/chat/agent/stream):
#     - One-directional: client POSTs once, server streams NDJSON lines back.
#     - Simple but no multiplexing: each message opens a new HTTP connection.
#     - Auth via Bearer token in HTTP headers.
#     - Can't send a follow-up/cancel mid-stream without aborting the connection.
#
#   WebSocket (/ws/chat, /ws/chat/agent):
#     - Full-duplex persistent connection: one handshake, many messages.
#     - Client sends JSON {"question": "...", "thread_id": "..."}; server streams
#       the same NDJSON event objects (type: token / agent1_result / metadata / error).
#     - Auth via ?token=<JWT> query param (headers unavailable in browser WS API).
#     - Connection stays open across turns — lower latency per turn, no re-auth.
#     - Frontend can send follow-up questions or a {"type":"cancel"} control message
#       without a new HTTP connection.
#     - Better suited for real-time, multi-turn interactions.
#
# Both sets of endpoints share identical business logic — they call the same
# rag/agent pipeline methods and perform the same usage logging.
# ══════════════════════════════════════════════════════════════════════════════

def _decode_ws_token(token: str) -> dict:
    """Decode JWT from WebSocket query param. Returns user dict or raises."""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        email = payload.get("sub")
        if not email:
            raise ValueError("Invalid token payload")
    except jwt.PyJWTError as exc:
        raise ValueError(f"Invalid or expired token: {exc}")

    if not rag or not rag.db:
        raise ValueError("Database not ready")

    user = rag.db.rbac.get_user_by_email(email)
    if not user:
        raise ValueError("User not found")
    if not user.get("is_active", True):
        raise ValueError("Account is blocked")
    return user


@app.websocket("/ws/chat")
async def ws_chat(websocket: WebSocket, token: str = ""):
    """
    WebSocket endpoint — standard RAG streaming.

    Handshake: ws://host/ws/chat?token=<JWT>
    Client sends: {"question": "...", "thread_id": "..."}
    Server sends: same NDJSON event objects as /api/chat/stream
                  (type: token | metadata | error)
    """
    try:
        user = _decode_ws_token(token)
    except ValueError as e:
        await websocket.close(code=4001, reason=str(e))
        return

    await websocket.accept()
    uid = user["email"]

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                req = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_text(json.dumps({"type": "error", "detail": "Invalid JSON"}))
                continue

            # Allow graceful client-initiated close
            if req.get("type") == "close":
                break

            question  = (req.get("question") or "").strip()
            thread_id = req.get("thread_id", "")

            if not question:
                await websocket.send_text(json.dumps({"type": "error", "detail": "Question cannot be empty"}))
                continue

            if rag is None:
                await websocket.send_text(json.dumps({"type": "error", "detail": "RAG system not initialized"}))
                continue

            thread = threads.get_thread(uid, thread_id)
            if not thread:
                await websocket.send_text(json.dumps({"type": "error", "detail": "Thread not found"}))
                continue

            chroma_filter = rag.db.rbac.get_chroma_filter(user) if rag.db and rag.db.rbac else None

            try:
                meta = None
                for line in rag.query_stream(question, user_id=uid, memory=thread.memory,
                                             chroma_filter=chroma_filter):
                    data = json.loads(line)
                    if data["type"] == "metadata":
                        meta = data
                    else:
                        await websocket.send_text(line)

                if meta:
                    u = meta["token_usage"]
                    record = rag.tracker.record(
                        prompt_tokens=u["prompt_tokens"],
                        completion_tokens=u["completion_tokens"],
                    )
                    rag.db.log_query(
                        session_id=rag.session_id, query_id=record.query_id,
                        question=meta["question"], answer=meta["answer"],
                        prompt_tokens=u["prompt_tokens"], completion_tokens=u["completion_tokens"],
                        elapsed_sec=meta["elapsed_sec"], retrieval_hit=meta["retrieval_hit"],
                        sources=meta["sources"],
                    )
                    if rag.db.rbac and user.get("id"):
                        rag.db.rbac.log_usage(user_id=user["id"],
                                              tokens_prompt=u["prompt_tokens"],
                                              tokens_completion=u["completion_tokens"])
                    thread.add_message("user", question)
                    thread.add_message("assistant", meta["answer"],
                                       sources=meta["sources"], token_usage=u,
                                       elapsed_sec=meta["elapsed_sec"])
                    if len(thread.messages) == 2:
                        thread.title = question[:40] + ("..." if len(question) > 40 else "")
                    meta["thread_id"] = thread_id
                    meta["mode"] = "standard"
                    await websocket.send_text(json.dumps(meta))

            except Exception as e:
                await websocket.send_text(json.dumps({"type": "error", "detail": str(e)}))

    except WebSocketDisconnect:
        pass  # Client closed normally


@app.websocket("/ws/chat/agent")
async def ws_chat_agent(websocket: WebSocket, token: str = ""):
    """
    WebSocket endpoint — two-agent RAG streaming.

    Handshake: ws://host/ws/chat/agent?token=<JWT>
    Client sends: {"question": "...", "thread_id": "..."}
    Server sends: same NDJSON event objects as /api/chat/agent/stream
                  (type: token | agent1_result | agent2_meta | metadata | error)
    """
    try:
        user = _decode_ws_token(token)
    except ValueError as e:
        await websocket.close(code=4001, reason=str(e))
        return

    await websocket.accept()
    uid = user["email"]

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                req = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_text(json.dumps({"type": "error", "detail": "Invalid JSON"}))
                continue

            if req.get("type") == "close":
                break

            question  = (req.get("question") or "").strip()
            thread_id = req.get("thread_id", "")

            if not question:
                await websocket.send_text(json.dumps({"type": "error", "detail": "Question cannot be empty"}))
                continue

            if agent_runner is None:
                await websocket.send_text(json.dumps({"type": "error", "detail": "Agent pipeline not initialized"}))
                continue

            thread = threads.get_thread(uid, thread_id)
            if not thread:
                await websocket.send_text(json.dumps({"type": "error", "detail": "Thread not found"}))
                continue

            chroma_filter = rag.db.rbac.get_chroma_filter(user) if rag.db and rag.db.rbac else None

            try:
                meta = None
                for line in agent_runner.run_stream(question, user_id=uid, memory=thread.memory,
                                                    chroma_filter=chroma_filter):
                    data = json.loads(line)
                    if data["type"] == "metadata":
                        meta = data
                    else:
                        await websocket.send_text(line)

                if meta:
                    u = meta["token_usage"]
                    record = rag.tracker.record(
                        prompt_tokens=u["prompt_tokens"],
                        completion_tokens=u["completion_tokens"],
                    )
                    rag.db.log_query(
                        session_id=rag.session_id, query_id=record.query_id,
                        question=meta["question"], answer=meta["answer"],
                        prompt_tokens=u["prompt_tokens"], completion_tokens=u["completion_tokens"],
                        elapsed_sec=meta["elapsed_sec"], retrieval_hit=meta["retrieval_hit"],
                        sources=meta["sources"],
                    )
                    if rag.db.rbac and user.get("id"):
                        rag.db.rbac.log_usage(user_id=user["id"],
                                              tokens_prompt=u["prompt_tokens"],
                                              tokens_completion=u["completion_tokens"])
                    thread.add_message("user", question)
                    thread.add_message("assistant", meta["answer"],
                                       sources=meta["sources"], token_usage=u,
                                       elapsed_sec=meta["elapsed_sec"])
                    if thread.messages:
                        thread.messages[-1].agent_trail = meta.get("agent_trail")
                        thread.messages[-1].mode = "agent"
                    if len(thread.messages) == 2:
                        thread.title = question[:40] + ("..." if len(question) > 40 else "")
                    meta["thread_id"] = thread_id
                    meta["mode"] = "agent"
                    await websocket.send_text(json.dumps(meta))

            except Exception as e:
                await websocket.send_text(json.dumps({"type": "error", "detail": str(e)}))

    except WebSocketDisconnect:
        pass  # Client closed normally


# ── Static + index ─────────────────────────────────────────────────────────────

static_dir = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(static_dir, exist_ok=True)
app.mount("/static", StaticFiles(directory=static_dir), name="static")

@app.get("/dashboard")
def serve_dashboard():
    dashboard_path = os.path.join(static_dir, "dashboard.html")
    if not os.path.exists(dashboard_path):
        raise HTTPException(status_code=404, detail="dashboard.html not found.")
    return FileResponse(dashboard_path)

@app.get("/")
def serve_index():
    index_path = os.path.join(static_dir, "index.html")
    if not os.path.exists(index_path):
        raise HTTPException(status_code=404, detail="index.html not found.")
    return FileResponse(index_path)

@app.on_event("shutdown")
def shutdown_event():
    if rag is not None:
        rag.session_summary()
        rag.close()

# ══════════════════════════════════════════════════════════════════════════════
# ADMIN ROUTER
# All routes require role == 'admin' in the JWT (enforced by require_admin).
# Admins never interact with ChromaDB — these are pure MySQL/analytics routes.
# ══════════════════════════════════════════════════════════════════════════════

def require_admin(user: dict = Depends(get_current_user)) -> dict:
    """
    FastAPI dependency — rejects any token whose role is not 'admin'.
    Attach as Depends(require_admin) on every admin route.
    """
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin access required.")
    return user


# ── GET /api/admin/users ───────────────────────────────────────────────────────
# Returns every non-admin user with their is_active status.

@app.get("/api/admin/users")
def admin_list_users(admin: dict = Depends(require_admin)):
    """List all users (parents + children) with blocked/active status."""
    if not rag or not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready.")
    users = rag.db.rbac.admin_list_users()
    return {"users": users}


# ── PATCH /api/admin/users/{user_id}/block ────────────────────────────────────

@app.patch("/api/admin/users/{user_id}/block")
def admin_block_user(user_id: int, admin: dict = Depends(require_admin)):
    """Block a user — they will receive 403 on their next request."""
    if not rag or not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready.")
    ok = rag.db.rbac.admin_set_active(user_id, is_active=False)
    if not ok:
        raise HTTPException(status_code=404, detail="User not found or is an admin.")
    return {"message": f"User {user_id} blocked."}


# ── PATCH /api/admin/users/{user_id}/unblock ─────────────────────────────────

@app.patch("/api/admin/users/{user_id}/unblock")
def admin_unblock_user(user_id: int, admin: dict = Depends(require_admin)):
    """Restore access for a previously blocked user."""
    if not rag or not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready.")
    ok = rag.db.rbac.admin_set_active(user_id, is_active=True)
    if not ok:
        raise HTTPException(status_code=404, detail="User not found or is an admin.")
    return {"message": f"User {user_id} unblocked."}


# ── PATCH /api/admin/users/{user_id} — edit role / password ──────────────────

class AdminEditUserRequest(BaseModel):
    role: Optional[str] = None          # 'parent' | 'child'
    new_password: Optional[str] = None  # plain-text; will be hashed server-side

@app.patch("/api/admin/users/{user_id}")
def admin_edit_user(user_id: int, body: AdminEditUserRequest,
                    admin: dict = Depends(require_admin)):
    """Update a user's role and/or password."""
    if not rag or not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready.")
    if body.role and body.role not in ("parent", "child"):
        raise HTTPException(status_code=400, detail="Role must be 'parent' or 'child'.")
    password_hash = None
    if body.new_password:
        if len(body.new_password) < 6:
            raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")
        # BUG FIX: was using raw bcrypt.hashpw, bypassing the SHA-256 pre-hash in hash_password()
        # This caused login to fail for admin-reset passwords because verify_password() uses the pre-hash
        password_hash = hash_password(body.new_password)
    ok = rag.db.rbac.admin_edit_user(user_id, role=body.role, password_hash=password_hash)
    if not ok:
        raise HTTPException(status_code=404, detail="User not found or is an admin.")
    return {"message": f"User {user_id} updated."}


# ── PATCH /api/admin/users/{user_id}/token-limit ──────────────────────────────

class AdminTokenLimitRequest(BaseModel):
    token_limit: Optional[int] = None   # None / null = remove cap; int > 0 = daily cap

@app.patch("/api/admin/users/{user_id}/token-limit")
def admin_set_token_limit(user_id: int, body: AdminTokenLimitRequest,
                          admin: dict = Depends(require_admin)):
    """
    Set or remove a daily token cap for a user.

    Body: {"token_limit": 50000}   → cap at 50 000 tokens per 24 h
          {"token_limit": null}    → remove cap (unlimited)

    The limit is checked against rolling 24-hour token usage stored in
    rag_usage_logs. All four chat endpoints enforce it before hitting the LLM.
    """
    if not rag or not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready.")
    if body.token_limit is not None and body.token_limit <= 0:
        raise HTTPException(status_code=400, detail="token_limit must be a positive integer or null.")
    ok = rag.db.rbac.admin_set_token_limit(user_id, body.token_limit)
    if not ok:
        raise HTTPException(status_code=404, detail="User not found or is an admin.")
    msg = (f"Token limit set to {body.token_limit:,} tokens/day."
           if body.token_limit else "Token limit removed (unlimited).")
    return {"message": msg, "user_id": user_id, "token_limit": body.token_limit}


# ── GET /api/admin/usage ──────────────────────────────────────────────────────

@app.get("/api/admin/usage")
def admin_usage_stats(days: int = 30, admin: dict = Depends(require_admin)):
    """
    Per-user token usage aggregated over the last `days` days (default 30).
    Query param: ?days=7  for the last week, etc.
    """
    if not rag or not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready.")
    stats = rag.db.rbac.admin_usage_stats(days=days)
    return {"days": days, "stats": stats}


# ── POST /api/admin/signup ────────────────────────────────────────────────────
# Convenience endpoint to create the first admin from the command line.
# Disable or restrict this in production once the admin account exists.

@app.post("/api/admin/signup", status_code=201)
def admin_signup(body: AuthRequest, admin: dict = Depends(require_admin)):
    """
    Create a new admin account. Requires an existing admin token.
    This prevents public admin registration.
    """
    if not rag or not rag.db or not rag.db.rbac:
        raise HTTPException(status_code=500, detail="Database not ready.")
    hashed_pw = hash_password(body.password)
    uid = rag.db.rbac.create_admin_user(body.email, hashed_pw)
    if not uid:
        raise HTTPException(status_code=400, detail="Email already taken or DB error.")
    return {"message": "Admin account created.", "user_id": uid}

# Add to api.py — one line
@app.get("/admin")
def serve_admin():
    return FileResponse(os.path.join(static_dir, "admin.html"))
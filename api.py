from fastapi import FastAPI, HTTPException, UploadFile, File, Depends, Security
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr
from typing import Optional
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
import bcrypt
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

def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security)) -> str:
    try:
        payload = jwt.decode(credentials.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("sub")
        if user_id is None:
            raise HTTPException(status_code=401, detail="Invalid token payload")
        return str(user_id)
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

@app.post("/api/auth/signup")
def signup(body: AuthRequest):
    print(f">>> SIGNUP called: {body.email}")
    if not rag or not rag.db:
        raise HTTPException(status_code=500, detail="Database not ready")
    hashed_pw = hash_password(body.password)
    user_id = rag.db.create_user(body.email, hashed_pw)
    if not user_id:
        raise HTTPException(status_code=400, detail="User already exists or DB error")
    return {"message": "User created successfully"}

@app.post("/api/auth/login")
def login(body: AuthRequest):
    print(f">>> LOGIN called: {body.email}")
    if not rag or not rag.db:
        raise HTTPException(status_code=500, detail="Database not ready")
    user = rag.db.get_user_by_email(body.email)
    if not user or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    
    expires = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=24)
    token = jwt.encode({"sub": str(user["email"]), "exp": expires}, SECRET_KEY, algorithm=ALGORITHM)
    return {"access_token": token, "token_type": "bearer", "user_id": user["email"]}

class CreateThreadRequest(BaseModel):
    title: Optional[str] = None

class RenameThreadRequest(BaseModel):
    title: str

# ── Thread endpoints ───────────────────────────────────────────────────────────

@app.get("/api/threads")
def list_threads(user_id: str = Depends(get_current_user)):
    return {"threads": threads.list_threads(user_id)}

@app.post("/api/threads")
def create_thread(body: CreateThreadRequest, user_id: str = Depends(get_current_user)):
    thread = threads.create_thread(user_id=user_id, title=body.title)
    return thread.to_dict()

@app.delete("/api/threads/{thread_id}")
def delete_thread(thread_id: str, user_id: str = Depends(get_current_user)):
    if len(threads.list_threads(user_id)) <= 1:
        raise HTTPException(status_code=400, detail="Cannot delete the last thread.")
    if not threads.delete_thread(user_id, thread_id):
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"message": "Thread deleted."}

@app.patch("/api/threads/{thread_id}")
def rename_thread(thread_id: str, body: RenameThreadRequest, user_id: str = Depends(get_current_user)):
    if not body.title.strip():
        raise HTTPException(status_code=400, detail="Title cannot be empty.")
    if not threads.rename_thread(user_id, thread_id, body.title.strip()):
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"message": "Thread renamed."}

@app.get("/api/threads/{thread_id}/messages")
def get_thread_messages(thread_id: str, user_id: str = Depends(get_current_user)):
    thread = threads.get_thread(user_id, thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"messages": threads.get_messages(user_id, thread_id)}

# ── Standard chat endpoint ─────────────────────────────────────────────────────

@app.post("/api/chat")
def chat_endpoint(request: QueryRequest, user_id: str = Depends(get_current_user)):
    if rag is None:
        raise HTTPException(status_code=500, detail="RAG system not initialized.")
    if not request.question or not request.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

    thread = threads.get_thread(user_id, request.thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")

    question = request.question.strip()

    try:
        original_memory = rag.memory
        rag.memory      = thread.memory

        result = rag.query(question, user_id=user_id, verbose=False)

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
def agent_chat_endpoint(request: QueryRequest, user_id: str = Depends(get_current_user)):
    if agent_runner is None:
        raise HTTPException(status_code=500, detail="Agent pipeline not initialized.")
    if not request.question or not request.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

    thread = threads.get_thread(user_id, request.thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")

    question = request.question.strip()

    try:
        # Run two-agent pipeline with this thread's memory
        result = agent_runner.run(question=question, user_id=user_id, memory=thread.memory)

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

        # Store in thread message log
        thread.add_message("user", question)
        thread.add_message(
            "assistant",
            result["answer"],
            sources          = result["sources"],
            token_usage      = u,
            elapsed_sec      = result["elapsed_sec"],
        )
        # Store agent_trail in last message for display on reload
        if thread.messages:
            thread.messages[-1].agent_trail = result.get("agent_trail")

        if len(thread.messages) == 2:
            thread.title = question[:40] + ("..." if len(question) > 40 else "")

        return {**result, "thread_id": request.thread_id}

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ── Streaming chat endpoints ───────────────────────────────────────────────────

@app.post("/api/chat/stream")
def chat_stream_endpoint(request: QueryRequest, user_id: str = Depends(get_current_user)):
    """Standard RAG with token-by-token streaming (NDJSON)."""
    if rag is None:
        raise HTTPException(status_code=500, detail="RAG system not initialized.")
    if not request.question or not request.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

    thread = threads.get_thread(user_id, request.thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")

    question = request.question.strip()

    def generate():
        try:
            full_answer = ""
            meta = None
            for line in rag.query_stream(question, user_id=user_id, memory=thread.memory):
                data = json.loads(line)
                if data["type"] == "metadata":
                    meta = data
                else:
                    yield line
            # Last: yield metadata with thread_id + save to DB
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
def agent_chat_stream_endpoint(request: QueryRequest, user_id: str = Depends(get_current_user)):
    """Two-agent RAG with token-by-token streaming (NDJSON)."""
    if agent_runner is None:
        raise HTTPException(status_code=500, detail="Agent pipeline not initialized.")
    if not request.question or not request.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

    thread = threads.get_thread(user_id, request.thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")

    question = request.question.strip()

    def generate():
        try:
            meta = None
            for line in agent_runner.run_stream(question, user_id=user_id, memory=thread.memory):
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
                thread.add_message("user", question)
                thread.add_message("assistant", meta["answer"],
                    sources=meta["sources"], token_usage=u,
                    elapsed_sec=meta["elapsed_sec"])
                if thread.messages:
                    thread.messages[-1].agent_trail = meta.get("agent_trail")
                if len(thread.messages) == 2:
                    thread.title = question[:40] + ("..." if len(question) > 40 else "")
                meta["thread_id"] = request.thread_id
                yield json.dumps(meta) + "\n"
        except Exception as e:
            yield json.dumps({"type": "error", "detail": str(e)}) + "\n"

    return StreamingResponse(generate(), media_type="application/x-ndjson")


# ── History / memory ───────────────────────────────────────────────────────────

@app.get("/api/history")
def get_history(thread_id: Optional[str] = None, user_id: str = Depends(get_current_user)):
    if rag is None:
        return {"history": []}
    if thread_id:
        memory = threads.get_memory(user_id, thread_id)
        if not memory:
            return {"history": []}
        return {"history": [
            {"question": t.question, "answer": t.answer}
            for t in memory._history
        ]}
    all_t = threads.list_threads(user_id)
    if not all_t:
        return {"history": []}
    memory = threads.get_memory(user_id, all_t[0]["id"])
    return {"history": [
        {"question": t.question, "answer": t.answer}
        for t in (memory._history if memory else [])
    ]}

@app.delete("/api/history")
def clear_history(thread_id: Optional[str] = None, user_id: str = Depends(get_current_user)):
    if rag is None:
        return {"message": "RAG not initialized"}
    if thread_id:
        memory = threads.get_memory(user_id, thread_id)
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
def get_sources(user_id: str = Depends(get_current_user)):
    docs_dir = os.path.join(".", "documents", user_id)
    if not os.path.exists(docs_dir):
        return {"sources": []}
    files = [
        f for f in os.listdir(docs_dir)
        if os.path.isfile(os.path.join(docs_dir, f))
        and not f.startswith(".")
        and f.lower().endswith((".txt", ".pdf"))
    ]
    return {"sources": files}

@app.post("/api/sources")
async def upload_source(file: UploadFile = File(...), user_id: str = Depends(get_current_user)):
    if rag is None:
        raise HTTPException(status_code=500, detail="RAG system not initialized.")
    if not file.filename.lower().endswith((".txt", ".pdf")):
        raise HTTPException(status_code=400, detail="Only .txt and .pdf files are supported.")
    file.file.seek(0, 2)
    file_size = file.file.tell()
    file.file.seek(0)
    if file_size > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large. Max 10MB.")
    docs_dir = os.path.join(".", "documents", user_id)
    os.makedirs(docs_dir, exist_ok=True)
    file_path = os.path.join(docs_dir, file.filename)
    try:
        with open(file_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
        rag.add_document(file_path, user_id=user_id)
        # Refresh Agent 1's vectorstore reference
        agent_runner.agent1.vectorstore = rag.vectorstore
        return {"filename": file.filename, "message": "Uploaded and ingested successfully."}
    except Exception as e:
        if os.path.exists(file_path):
            os.remove(file_path)
        raise HTTPException(status_code=500, detail=str(e))

@app.delete("/api/sources/{filename}")
def delete_source(filename: str, user_id: str = Depends(get_current_user)):
    if rag is None:
        raise HTTPException(status_code=500, detail="RAG system not initialized.")
    if ".." in filename or "/" in filename or "\\" in filename:
        raise HTTPException(status_code=400, detail="Invalid filename.")
    try:
        rag.remove_document(filename, user_id=user_id)
        if agent_runner is not None:
            agent_runner.agent1.vectorstore = rag.vectorstore
        return {"message": f"Deleted {filename} successfully."}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="File not found.")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ── Static + index ─────────────────────────────────────────────────────────────

static_dir = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(static_dir, exist_ok=True)
app.mount("/static", StaticFiles(directory=static_dir), name="static")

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

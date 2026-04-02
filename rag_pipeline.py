"""
RAG Pipeline using Llama 3.2 (via Ollama) with:
- Strict source grounding (no hallucinations outside source)
- Token usage tracking via tiktoken / transformers tokenizer
- MySQL persistence for per-query and session token logs
"""

import os
import time
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()  # loads .env from the current directory

# Vector store
try:
    from langchain_chroma import Chroma
except ImportError:
    from langchain_community.vectorstores import Chroma

# Text splitter
from langchain_text_splitters import RecursiveCharacterTextSplitter

# Document loaders
from langchain_community.document_loaders import TextLoader, PyPDFLoader

# Ollama — use langchain_ollama (v0.3+) with fallback to langchain_community
try:
    from langchain_ollama import OllamaEmbeddings, OllamaLLM as Ollama
except ImportError:
    from langchain_community.embeddings import OllamaEmbeddings
    from langchain_community.llms import Ollama

# Token tracking, MySQL persistence & conversation memory
from tokenizer_tracker import TokenTracker
from db_manager import DBManager
from conversation_memory import ConversationMemory

# ── Configuration ──────────────────────────────────────────────────────────────

OLLAMA_MODEL  = "llama3.2"
EMBED_MODEL   = "nomic-embed-text"
CHROMA_DIR    = "./chroma_db"
DOCS_DIR      = "./documents"
CHUNK_SIZE    = 400
CHUNK_OVERLAP = 50
TOP_K         = 12
SCORE_THRESH  = 0.03
MEMORY_TURNS  = 5                   # Number of past Q&A turns to keep in memory

# MySQL config — loaded from .env file
DB_CONFIG = dict(
    host     = os.getenv("DB_HOST",     "localhost"),
    port     = int(os.getenv("DB_PORT", "3306")),
    user     = os.getenv("DB_USER",     "root"),
    password = os.getenv("DB_PASSWORD", ""),
    database = os.getenv("DB_NAME",     "rag_db"),
)

# ── System Prompt ──────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """You are a helpful document assistant. Answer the user's question using ONLY the context provided below, which comes exclusively from the user's uploaded files.

- Read the context carefully and extract the relevant information to answer the question.
- If the context contains the answer, provide a clear and complete answer based on it.
- Only if the context truly does not contain any information related to the question, respond with exactly: "I cannot answer this question based on the provided documents."
- Do NOT use any outside knowledge. Do NOT guess. Do NOT make up information.
- Do NOT use Markdown formatting like **bold** or *italics*. Answer in plain text.
- Cite the source filename at the end of your answer.
"""

# ── RAG Pipeline ───────────────────────────────────────────────────────────────

class RAGPipeline:
    def __init__(self):
        # Token tracker (in-memory, no DB config — DB handled by DBManager only)
        self.tracker = TokenTracker(model_name=OLLAMA_MODEL)

        self.vectorstore = None
        self.llm = Ollama(model=OLLAMA_MODEL, temperature=0.0)

        # MySQL — connect and start a session row
        self.db = DBManager(**DB_CONFIG)
        self.session_id = self.db.start_session(
            model_name=OLLAMA_MODEL,
            token_backend=self.tracker._backend,
        )

        self._init_vectorstore()

        # Conversation memory — rolling window of last N turns
        self.memory = ConversationMemory(max_turns=MEMORY_TURNS)

    # ── Ingestion ──────────────────────────────────────────────────────────────

    def _load_documents(self):
        docs = []
        docs_path = Path(DOCS_DIR)
        docs_path.mkdir(exist_ok=True)

        for file in docs_path.glob("*.txt"):
            loader = TextLoader(str(file), encoding="utf-8")
            user_docs = loader.load()
            for d in user_docs:
                d.metadata["user_id"] = "default_user"
            docs.extend(user_docs)

        for file in docs_path.glob("*.pdf"):
            loader = PyPDFLoader(str(file))
            user_docs = loader.load()
            for d in user_docs:
                d.metadata["user_id"] = "default_user"
            docs.extend(user_docs)

        for user_dir in docs_path.iterdir():
            if not user_dir.is_dir():
                continue
            user_id = user_dir.name
            for file in user_dir.glob("*.txt"):
                loader = TextLoader(str(file), encoding="utf-8")
                user_docs = loader.load()
                for d in user_docs:
                    d.metadata["user_id"] = user_id
                docs.extend(user_docs)

            for file in user_dir.glob("*.pdf"):
                loader = PyPDFLoader(str(file))
                user_docs = loader.load()
                for d in user_docs:
                    d.metadata["user_id"] = user_id
                docs.extend(user_docs)

        if not docs:
            print("Warning: No documents found in ./documents/")
        else:
            print(f"Loaded {len(docs)} document(s) from {DOCS_DIR}")
        return docs

    def _init_vectorstore(self):
        embeddings = OllamaEmbeddings(model=EMBED_MODEL)

        if Path(CHROMA_DIR).exists():
            print(f"Loading existing vector store from {CHROMA_DIR}")
            self.vectorstore = Chroma(
                persist_directory=CHROMA_DIR,
                embedding_function=embeddings
            )
        else:
            print("Building vector store from documents...")
            docs = self._load_documents()
            if not docs:
                self.vectorstore = Chroma(
                    persist_directory=CHROMA_DIR,
                    embedding_function=embeddings
                )
                return

            splitter = RecursiveCharacterTextSplitter(
                chunk_size=CHUNK_SIZE,
                chunk_overlap=CHUNK_OVERLAP,
                add_start_index=True
            )
            chunks = splitter.split_documents(docs)
            print(f"   -> {len(chunks)} chunks created")

            self.vectorstore = Chroma.from_documents(
                documents=chunks,
                embedding=embeddings,
                persist_directory=CHROMA_DIR
            )
            print(f"Vector store saved to {CHROMA_DIR}")

    def add_document(self, file_path: str, user_id: str,
                     doc_id: str = None, tags: list = None):
        """
        Ingest a document into ChromaDB with RBAC metadata.

        Chunk metadata:
          user_id   – uploader's email  (legacy parent filter)
          owner_id  – same as user_id   (RBAC child $and filter)
          doc_id    – stable document id (defaults to filename)
          tag       – first tag string, if provided
        """
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        loader = PyPDFLoader(file_path) if path.suffix == ".pdf" else TextLoader(file_path)
        docs = loader.load()

        effective_doc_id = doc_id or path.name
        effective_tag    = (tags or [None])[0]

        for d in docs:
            d.metadata["user_id"]  = user_id
            d.metadata["owner_id"] = user_id
            d.metadata["doc_id"]   = effective_doc_id
            if effective_tag:
                d.metadata["tag"] = effective_tag

        splitter = RecursiveCharacterTextSplitter(
            chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP
        )
        chunks = splitter.split_documents(docs)
        self.vectorstore.add_documents(chunks)
        print(f"Added {len(chunks)} chunks from {path.name} for {user_id} "
              f"[doc_id={effective_doc_id}]")

    def remove_document(self, filename: str, user_id: str):
        path = Path(DOCS_DIR) / user_id / filename
        if not path.exists():
            raise FileNotFoundError(f"File not found: {path}")

        if self.vectorstore is not None:
            try:
                collection = self.vectorstore._collection
                results = collection.get(where={"user_id": user_id}, include=["metadatas"])
                ids_to_delete = []
                for idx, metadata in zip(results["ids"], results["metadatas"]):
                    source = metadata.get("source", "")
                    if filename in source:
                        ids_to_delete.append(idx)
                
                if ids_to_delete:
                    collection.delete(ids=ids_to_delete)
                    print(f"Deleted {len(ids_to_delete)} chunks for {filename} from Chroma.")
            except Exception as e:
                print(f"Error removing from chroma: {e}")
        
        os.remove(path)
        print(f"Deleted file {path}")

    # ── Retrieval ──────────────────────────────────────────────────────────────

    def _retrieve(self, query: str, user_id: str, chroma_filter: dict = None):
        if self.vectorstore is None:
            return []

        # Use caller-supplied RBAC filter when provided; fall back to simple user_id filter
        effective_filter = chroma_filter if chroma_filter is not None else {"user_id": user_id}

        results = self.vectorstore.similarity_search_with_relevance_scores(
            query, k=TOP_K, score_threshold=SCORE_THRESH, filter=effective_filter
        )
        print(f"Retrieved {len(results)} chunk(s) for {user_id} — "
              f"scores: {[round(s, 3) for _, s in results]}")
        return results

    def _build_context(self, retrieved):
        if not retrieved:
            return ""
        parts = []
        for i, (doc, score) in enumerate(retrieved, 1):
            source   = doc.metadata.get("source", "unknown")
            page     = doc.metadata.get("page", "")
            page_str = f", page {page}" if page != "" else ""
            parts.append(
                f"[{i}] Source: {Path(source).name}{page_str} "
                f"(relevance: {score:.2f})\n"
                f"{doc.page_content.strip()}"
            )
        return "\n\n---\n\n".join(parts)

    # ── Inference ──────────────────────────────────────────────────────────────

    def query(self, question: str, user_id: str, verbose: bool = True,
              chroma_filter: dict = None) -> dict:
        t0 = time.time()

        # 1. Retrieve
        retrieved = self._retrieve(question, user_id=user_id, chroma_filter=chroma_filter)

        # 2. No chunks → refuse
        if not retrieved:
            answer            = "I cannot answer this question based on the provided documents."
            prompt_tokens     = self.tracker.count(SYSTEM_PROMPT + question)
            completion_tokens = self.tracker.count(answer)
            result = {
                "question":      question,
                "answer":        answer,
                "sources":       [],
                "token_usage": {
                    "prompt_tokens":     prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens":      prompt_tokens + completion_tokens,
                },
                "elapsed_sec":   round(time.time() - t0, 2),
                "retrieval_hit": False,
            }
            if verbose:
                self._print_result(result)
            return result

        # 3. Build prompt with conversation history
        context      = self._build_context(retrieved)
        history_block = self.memory.build_history_block()
        history_section = f"{history_block}\n\n" if history_block else ""

        prompt = (
            f"Use the following context excerpts to answer the question.\n"
            f"If the answer is in the context, answer it clearly.\n"
            f"If the answer is NOT in the context, say exactly: "
            f"\"I cannot answer this question based on the provided documents.\"\n"
            f"Do not use outside knowledge.\n\n"
            f"=== CONTEXT ===\n{context}\n\n"
            f"{history_section}"
            f"=== QUESTION ===\n{question}\n\n"
            f"=== ANSWER ===\n"
        )

        # 4. Token count (prompt)
        prompt_tokens = self.tracker.count(prompt)

        # 5. LLM call
        answer = self.llm.invoke(prompt).strip()

        # 6. Store turn in conversation memory
        self.memory.add(question=question, answer=answer)

        # 7. Token count (completion)
        completion_tokens = self.tracker.count(answer)

        # 8. Sources
        sources = list({
            Path(doc.metadata.get("source", "unknown")).name
            for doc, _ in retrieved
        })

        result = {
            "question":  question,
            "answer":    answer,
            "sources":   sources,
            "token_usage": {
                "prompt_tokens":     prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens":      prompt_tokens + completion_tokens,
            },
            "elapsed_sec":   round(time.time() - t0, 2),
            "retrieval_hit": True,
        }

        if verbose:
            self._print_result(result)
        return result

    # ── Streaming query ────────────────────────────────────────────────────────

    def query_stream(self, question: str, user_id: str, memory=None,
                     chroma_filter: dict = None):
        """
        Generator that yields JSON-lines for streaming responses.
        Each line is a dict serialised to JSON + newline.

        Line types:
          {"type": "token",    "text": "..."}
          {"type": "metadata", "sources": [...], "token_usage": {...},
                               "elapsed_sec": 0.0, "retrieval_hit": bool}
          {"type": "error",    "detail": "..."}
        """
        import json
        t0 = time.time()

        # Use the passed-in memory (thread-aware) or fall back to self.memory
        mem = memory if memory is not None else self.memory

        retrieved = self._retrieve(question, user_id=user_id, chroma_filter=chroma_filter)

        if not retrieved:
            answer = "I cannot answer this question based on the provided documents."
            pt = self.tracker.count(SYSTEM_PROMPT + question)
            ct = self.tracker.count(answer)
            for ch in answer:
                yield json.dumps({"type": "token", "text": ch}) + "\n"
            yield json.dumps({
                "type":          "metadata",
                "sources":       [],
                "token_usage":   {"prompt_tokens": pt, "completion_tokens": ct,
                                  "total_tokens": pt + ct},
                "elapsed_sec":   round(time.time() - t0, 2),
                "retrieval_hit": False,
                "question":      question,
                "answer":        answer,
            }) + "\n"
            return

        context       = self._build_context(retrieved)
        history_block = mem.build_history_block()
        history_section = f"{history_block}\n\n" if history_block else ""

        prompt = (
            f"Use the following context excerpts to answer the question.\n"
            f"If the answer is in the context, answer it clearly.\n"
            f"If the answer is NOT in the context, say exactly: "
            f"\"I cannot answer this question based on the provided documents.\"\n"
            f"Do not use outside knowledge.\n\n"
            f"=== CONTEXT ===\n{context}\n\n"
            f"{history_section}"
            f"=== QUESTION ===\n{question}\n\n"
            f"=== ANSWER ===\n"
        )

        prompt_tokens = self.tracker.count(prompt)

        # Stream from Ollama
        full_answer = ""
        try:
            for chunk in self.llm.stream(prompt):
                text = chunk if isinstance(chunk, str) else str(chunk)
                full_answer += text
                yield json.dumps({"type": "token", "text": text}) + "\n"
        except Exception as e:
            yield json.dumps({"type": "error", "detail": str(e)}) + "\n"
            return

        full_answer = full_answer.strip()
        mem.add(question=question, answer=full_answer)

        comp_tokens = self.tracker.count(full_answer)
        sources = list({
            Path(doc.metadata.get("source", "unknown")).name
            for doc, _ in retrieved
        })

        yield json.dumps({
            "type":          "metadata",
            "sources":       sources,
            "token_usage":   {"prompt_tokens":     prompt_tokens,
                              "completion_tokens": comp_tokens,
                              "total_tokens":      prompt_tokens + comp_tokens},
            "elapsed_sec":   round(time.time() - t0, 2),
            "retrieval_hit": True,
            "question":      question,
            "answer":        full_answer,
        }) + "\n"

    # ── Display ────────────────────────────────────────────────────────────────

    def _print_result(self, result: dict):
        print("\n" + "=" * 60)
        print("ANSWER")
        print("-" * 60)
        print(result["answer"])
        if result["sources"]:
            print("\nSources:", ", ".join(result["sources"]))
        u = result["token_usage"]
        print(f"\nToken Usage  |  "
              f"Prompt: {u['prompt_tokens']}  "
              f"Completion: {u['completion_tokens']}  "
              f"Total: {u['total_tokens']}")
        print(f"Elapsed: {result['elapsed_sec']}s")
        print("=" * 60 + "\n")

    def session_summary(self):
        """Print in-memory summary and flush final totals to MySQL."""
        self.tracker.print_summary()
        self.db.close_session(
            session_id       = self.session_id,
            total_prompt     = self.tracker.total_prompt_tokens,
            total_completion = self.tracker.total_completion_tokens,
            total_tokens     = self.tracker.total_tokens,
            query_count      = self.tracker.query_count,
        )

    def close(self):
        self.db.close()
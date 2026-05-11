"""
RAG REST API — Production-ready FastAPI server
"""

import os
os.environ["ANONYMIZED_TELEMETRY"] = "False"

from fastapi import FastAPI, HTTPException, BackgroundTasks
from contextlib import asynccontextmanager
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional, List
import logging

from src.rag_pipeline import RAGSystem, RAGConfig

logger = logging.getLogger(__name__)


rag = RAGSystem()
rag_loaded = False


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager for startup and shutdown events."""
    # Startup
    global rag_loaded
    try:
        rag.load()
        rag_loaded = True
        logger.info("RAG system loaded on startup.")
    except RuntimeError:
        logger.warning("No vector store found. Run /ingest first.")
    
    yield
    
    # Shutdown (if needed in future)
    logger.info("Shutting down RAG API...")



app = FastAPI(
    title="RAG API — Powered by Ollama",
    description="Ask questions about your documents using local LLMs. No API keys needed.",
    version="1.0.0",
    lifespan=lifespan,
)

# Allow frontend apps to call this API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)



class QuestionRequest(BaseModel):
    question: str

    class Config:
        json_schema_extra = {
            "example": {"question": "What is the main topic of the documents?"}
        }


class SourceDoc(BaseModel):
    content: str
    source: str
    page: str | int  


class AnswerResponse(BaseModel):
    question: str
    answer: str
    sources: List[SourceDoc]


class IngestRequest(BaseModel):
    directory: Optional[str] = None


class StatusResponse(BaseModel):
    status: str
    model: str
    embed_model: str
    vector_db: str
    ready: bool



@app.get("/", tags=["Health"])
def root():
    """Root endpoint"""
    return {"message": "RAG API is running 🚀", "docs": "/docs"}


@app.get("/status", response_model=StatusResponse, tags=["Health"])
def get_status():
    """Check if the system is loaded and ready."""
    config = RAGConfig()
    return StatusResponse(
        status="ready" if rag_loaded else "not_loaded",
        model=config.LLM_MODEL,
        embed_model=config.EMBED_MODEL,
        vector_db=config.PERSIST_DIR,
        ready=rag_loaded,
    )


@app.post("/ask", response_model=AnswerResponse, tags=["RAG"])
def ask_question(request: QuestionRequest):
    """
    Ask a question about your ingested documents.
    The answer is grounded in your documents — the LLM cannot hallucinate beyond them.
    """
    if not rag_loaded:
        raise HTTPException(
            status_code=503,
            detail="RAG system not ready. Run POST /ingest first.",
        )

    if not request.question.strip():
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

    try:
        result = rag.ask(request.question)
        
        # Convert page numbers to strings to match Pydantic model
        sources = []
        for s in result["sources"]:
            sources.append(SourceDoc(
                content=s["content"],
                source=s["source"],
                page=str(s["page"])  # Convert to string
            ))
        
        return AnswerResponse(
            question=result["question"],
            answer=result["answer"],
            sources=sources,
        )
    except Exception as e:
        logger.error(f"Error processing question: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Error processing question: {str(e)}"
        )


@app.post("/ingest", tags=["Management"])
def ingest_documents(request: IngestRequest, background_tasks: BackgroundTasks):
    """
    Ingest documents from the data directory into the vector store.
    Run this once when you add new documents.
    """
    global rag_loaded

    def do_ingest():
        global rag_loaded
        try:
            count = rag.ingest(request.directory)
            if count:
                rag.load()
                rag_loaded = True
                logger.info(f"Ingested {count} chunks successfully.")
        except Exception as e:
            logger.error(f"Ingestion failed: {e}", exc_info=True)

    background_tasks.add_task(do_ingest)
    config = RAGConfig()
    return {
        "message": "Ingestion started in background.",
        "directory": request.directory or config.DATA_DIR,
    }
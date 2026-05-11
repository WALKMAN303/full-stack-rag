"""
Tests for the RAG pipeline.
Run with: pytest tests/ -v

These tests use a small in-memory document so you don't
need Ollama running to verify the logic.
"""

import pytest
from unittest.mock import MagicMock, patch
from pathlib import Path
from langchain.schema import Document

from src.rag_pipeline import RAGConfig, DocumentIngester, RAGSystem


class TestRAGConfig:
    def test_default_values(self):
        config = RAGConfig()
        assert config.LLM_MODEL == "llama3.2"
        assert config.CHUNK_SIZE == 800
        assert config.CHUNK_OVERLAP == 150
        assert config.TOP_K == 4

    def test_custom_config(self):
        config = RAGConfig()
        config.LLM_MODEL = "mistral"
        config.CHUNK_SIZE = 500
        assert config.LLM_MODEL == "mistral"
        assert config.CHUNK_SIZE == 500



class TestDocumentIngester:
    def test_load_from_nonexistent_dir(self):
        config = RAGConfig()
        ingester = DocumentIngester(config)
        result = ingester.load_and_split("/nonexistent/path")
        assert result == []

    def test_splitter_config(self):
        config = RAGConfig()
        config.CHUNK_SIZE = 100
        config.CHUNK_OVERLAP = 20
        ingester = DocumentIngester(config)
        assert ingester.splitter._chunk_size == 100
        assert ingester.splitter._chunk_overlap == 20

    def test_split_document(self):
        config = RAGConfig()
        config.CHUNK_SIZE = 100
        config.CHUNK_OVERLAP = 10
        ingester = DocumentIngester(config)

        # Create a fake document long enough to be split
        long_text = "This is a test sentence. " * 20
        doc = Document(page_content=long_text, metadata={"source": "test.txt"})
        chunks = ingester.splitter.split_documents([doc])

        assert len(chunks) > 1, "Long document should be split into multiple chunks"
        for chunk in chunks:
            assert len(chunk.page_content) <= config.CHUNK_SIZE + 50


class TestRAGSystem:
    def test_init(self):
        rag = RAGSystem()
        assert rag.config is not None
        assert rag.ingester is not None
        assert rag.vector_manager is not None

    def test_ask_without_loading_raises(self):
        rag = RAGSystem()
        with pytest.raises(RuntimeError, match="not loaded"):
            rag.ask("What is this about?")

    def test_load_without_db_raises(self):
        config = RAGConfig()
        config.PERSIST_DIR = "/tmp/nonexistent_chroma_test"
        rag = RAGSystem(config=config)
        with pytest.raises(RuntimeError, match="No vector store found"):
            rag.load()

    @patch("src.rag_pipeline.VectorStoreManager.load_existing")
    @patch("src.rag_pipeline.VectorStoreManager.get_retriever")
    @patch("src.rag_pipeline.RAGChain.ask")
    def test_ask_returns_structured_result(self, mock_ask, mock_retriever, mock_load):
        """Test that ask() returns the expected shape."""
        mock_load.return_value = MagicMock()
        mock_retriever.return_value = MagicMock()
        mock_ask.return_value = {
            "question": "What is RAG?",
            "answer": "RAG stands for Retrieval-Augmented Generation.",
            "sources": [],
        }

        rag = RAGSystem()
        rag.load()
        result = rag.ask("What is RAG?")

        assert "question" in result
        assert "answer" in result
        assert "sources" in result



def test_api_imports():
    """Check the API module can be imported and exposes a FastAPI app instance."""
    from fastapi import FastAPI

    import app 
    app = getattr(app, "app", None)

    assert app is not None, "api.py must expose a module-level 'app' variable"
    assert isinstance(app, FastAPI), f"Expected FastAPI instance, got {type(app)}"
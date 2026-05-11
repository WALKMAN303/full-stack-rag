"""
RAG Pipeline - 100% local
No API keys, no cloud. Everything runs on local machine.

"""

#Importing all the required packages

import os
os.environ["ANONYMIZED_TELEMETRY"] = "False"
import logging
from pathlib import Path
from typing import List, Optional

from langchain_ollama import ChatOllama, OllamaEmbeddings
from langchain_chroma import Chroma
from langchain_community.document_loaders import (
    PyPDFLoader,
    TextLoader,
    DirectoryLoader,
    UnstructuredMarkdownLoader,
)

from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain.chains import create_retrieval_chain
from langchain.chains.combine_documents import create_stuff_documents_chain
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.documents import Document



Path("logs").mkdir(exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("logs/rag.log"),
    ]
)
logger = logging.getLogger(__name__)


class RAGConfig:

    """
    All settings live here. Change once - applies everywhere.
    """

    LLM_MODEL: str = "llama3.2"
    EMBED_MODEL: str = "nomic-embed-text"

    TEMPERATURE: float = 0.1
    MAX_TOKENS: int = 1024

    CHUNK_SIZE: int = 800
    CHUNK_OVERLAP: int = 150

    TOP_K: int = 4

    PERSIST_DIR: str = "./chroma_db"
    DATA_DIR: str = "./data"
    LOG_DIR: str = "./logs"

    CHAIN_TYPE: str = "stuff"
    SOURCE_PREVIEW_LEN: int = 300


class DocumentIngester:
    """
    Read documents from disk -> splits into chunks -> returns List[Documents].
    Supports: PDF, TXT, Markdown
    """
    def __init__(self,config: RAGConfig):
        self.config = config
        self.splitter = RecursiveCharacterTextSplitter(
            chunk_size = config.CHUNK_SIZE,
            chunk_overlap = config.CHUNK_OVERLAP,
            separators= ["\n\n", "\n", ". "," ", ""],
        )
    
    def load_and_split(self, directory: str) -> List[Document]:
        logger.info(f"Loading documents from : {directory}")
        all_docs = []

        path = Path(directory)
        if not path.exists():
            logger.error(f"Directory not found: {directory}")
            return []
        loaders = {
            "**/*.pdf": PyPDFLoader,
            "**/*.txt": TextLoader,
            "**/*.md": UnstructuredMarkdownLoader,
        }

        for glob_pattern, loader_cls in loaders.items():
            try:
                loader = DirectoryLoader(
                    directory,
                    glob=glob_pattern,
                    loader_cls=loader_cls,
                    show_progress=True,
                    use_multithreading=True,
                )
                docs = loader.load()
                logger.info(f"Loaded {len(docs)} docs via {glob_pattern}")
                all_docs.extend(docs)
            except Exception as e:
                logger.warning(f"Could not load {glob_pattern}: {e}")
        if not all_docs:
            logger.warning("No documents found! Add files to ./data/")
            return []
        
        chunks = self.splitter.split_documents(all_docs)
        logger.info(f"Split into {len(chunks)} chunks from {len(all_docs)} documents")
        return chunks
    

class VectorStoreManager:
    """
    Manging ChromaDB - the vector database
    """

    def __init__(self, config: RAGConfig):
        self.config = config
        self.embeddings = OllamaEmbeddings(model=config.EMBED_MODEL)
        self._store: Optional[Chroma] = None
    
    def build_from_documents(self, documents: List[Document]) -> Chroma:
        """ Embeding the documents and save to local disk"""
        logger.info(f"Building vector store with {len(documents)} chunks....")
        self._store = Chroma.from_documents(
            documents=documents,
            embedding=self.embeddings,
            persist_directory=self.config.PERSIST_DIR,
        )
        logger.info(f"Vector store saved to {self.config.PERSIST_DIR}")
        return self._store
    
    def load_existing(self) -> Optional[Chroma]:
        if not Path(self.config.PERSIST_DIR).exists():
            logger.warning("No existing vector store found. Run ingestion first.")
            return None
        
        logger.info(f"Loading vector store from: {self.config.PERSIST_DIR}")
        self._store = Chroma(
            persist_directory= self.config.PERSIST_DIR,
            embedding_function=self.embeddings,
        )
        count = self._store._collection.count()
        logger.info(f"Loaded store with {count} vectors")
        return self._store
    
    def get_retriever(self):
        """ Return the retriever config"""
        if not self._store:
            raise RuntimeError("Vector store not loaded. Call load_existing() first.")
        return self._store.as_retriever(
            search_type="similarity",
            search_kwargs = {"k": self.config.TOP_K},
        )
    
class RAGChain:
    """ Question -> Retrueve relevant chunks -> Pass to LLM -> Answer"""

    def __init__(self,config: RAGConfig, retriever):
        self.config = config
        self.retriever = retriever

        self.llm = ChatOllama(
            model=config.LLM_MODEL,
            temperature=config.TEMPERATURE,
            num_predict=config.MAX_TOKENS,
        )

        self.prompt = ChatPromptTemplate.from_messages([
            ("system",
            "You are a helpful assistant. Use only the context below to answer the question.\n" 
            "If the answer is not in the context, say \"I don't have enough information in the provided documents.\"\n" 
            "Do not make up information.\n\n"
            "Context: \n{context}"),
            ("human", "{input}"),
        ])

        required_vars = {"context", "input"}
        actual_vars = set(self.prompt.input_variables)
        missing = required_vars - actual_vars
        if missing:
            raise ValueError(
                f"RAGChain prompt is missing required variables: {missing}."
                f"Found: {actual_vars}"
            )
        combine_docs_chain = create_stuff_documents_chain(self.llm, self.prompt)
        
        self.chain = create_retrieval_chain(self.retriever, combine_docs_chain)
        logger.info(f"RAG chain ready - model: {config.LLM_MODEL}, chain: {config.CHAIN_TYPE}")

    def ask(self, question: str) -> dict:
        """Ask a question. Returns answer + source documents."""

        logger.info(f"Question: {question}")
        try:
            result = self.chain.invoke({"input": question})
        except Exception as e:
            logger.error(f"Chain invocation failed: {e}")
            return {
                "question": question,
                "answer": f"Error: could not get a response. Is ollama running? Details: {e}",
                "sources": [],
            }
        
        answer = result["answer"]
        sources = result.get("context", [])

        logger.info(f"Answer generated. Sources used: {len(sources)}")
        return {
            "question": question,
            "answer": answer,
            "sources": [
                {
                    "content": doc.page_content[:self.config.SOURCE_PREVIEW_LEN],
                    "source": doc.metadata.get("source", "Unknown"),
                    "page": doc.metadata.get("page","N/A"),
                }
                for doc in sources
            ],
        }
    

class RAGSystem:
    '''This is the Core part where you import app, API or CLI'''

    def __init__(self, config: Optional[RAGConfig] = None):
        self.config = config or RAGConfig()
        Path(self.config.LOG_DIR).mkdir(exist_ok=True)

        self.ingester = DocumentIngester(self.config)
        self.vector_manager = VectorStoreManager(self.config)
        self._chain: Optional[RAGChain] = None

    def ingest(self, directory: Optional[str] = None) -> int:
        data_dir = directory or self.config.DATA_DIR
        chunks = self.ingester.load_and_split(data_dir)
        if not chunks:
            return 0
        self.vector_manager.build_from_documents(chunks)
        return len(chunks)
    
    def load(self):
        store = self.vector_manager.load_existing()
        if not store:
            raise RuntimeError("No vector store found. Run rag.ingest() first.")
        retriver = self.vector_manager.get_retriever()
        self._chain = RAGChain(self.config, retriver)
        logger.info("RAG system ready")

    def ask(self,question: str) -> dict:
        if not self._chain:
            raise RuntimeError("System not loaded. Call rag.load() first.")
        return self._chain.ask(question)
    
    def ingest_and_load(self, directory: Optional[str]=None):
        self.ingest(directory)
        self.load()
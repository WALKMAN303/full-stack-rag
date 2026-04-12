# 📚 Advanced RAG System with Hierarchical RBAC

An enterprise-grade Retrieval-Augmented Generation (RAG) system featuring multi-agent orchestration, hierarchical Role-Based Access Control (RBAC), and persistent usage analytics.

## 🚀 Key Features

- **Brain**: Powered by **Llama 3.2** (via Ollama) with strict source grounding to prevent hallucinations.
- **Multi-Agent Orchestration**:
  - **Agent 1 (Source Locator)**: Intelligently identifies relevant documents and chunks.
  - **Agent 2 (Detail Extractor)**: Synthesizes final answers with explicit provenance and citations.
- **Hierarchical RBAC**: 
  - **Admin**: Superuser access for user management, usage analytics, and blocking/unblocking accounts.
  - **Parent**: Can create child accounts, upload private documents, and grant granular access (by file or tag) to children.
  - **Child**: Limited access based on parent-granted permissions.
- **Streaming & Real-time**: Supports both **NDJSON HTTP Streaming** and **Full-Duplex WebSockets** for low-latency responses.
- **Persistence Layer**: 
  - **MySQL**: Stores session logs, query history, usage data, and RBAC metadata.
  - **ChromaDB**: Fast vector storage for document embeddings.
- **Administrative Quota Control**: Dedicated admin interface to manage daily token limits, track real-time system usage, and enforce cost-control policies.
- **Analytics**: Built-in token tracking using `tiktoken` with historical usage reports and per-user consumption metrics.

---

## 🛠 Tech Stack

- **Backend**: Python 3.10+, FastAPI
- **RAG Framework**: LangChain, LangChain-Ollama
- **LLM**: Ollama (Llama 3.2)
- **Vector DB**: ChromaDB
- **Database**: MySQL (via `mysql-connector-python`)
- **Authentication**: JWT (PyJWT), Bcrypt hashing
- **Tokenizer**: Tiktoken (OpenAI base)

---

## 📂 Project Structure

```text
.
├── agents/                   # Multi-agent orchestration components
│   ├── source_locator.py     # Agent 1: Identifies relevant files/chunks
│   └── detail_extractor.py   # Agent 2: Generates answers with provenance
├── chroma_db/                # Local vector database storage (ignored by git)
├── documents/                # User document storage (PDF/TXT)
│   └── .gitkeep              # Ensures directory exists in git
├── static/                   # Frontend web application
│   ├── app.js                # Core frontend logic (WebSockets/Streaming)
│   ├── admin.html            # Admin dashboard UI
│   ├── index.html            # Chat interface
│   └── styles.css            # Premium UI styling
├── .env                      # Environment variables (secrets/db config)
├── .gitignore                # Git ignore rules
├── agent_pipeline.py         # Orchestrator for Agent 1 and Agent 2
├── api.py                    # FastAPI server (Routes, Auth, WebSockets)
├── conversation_memory.py    # Sliding window memory for conversation turns
├── db_manager.py             # MySQL connection pool & core persistence
├── main.py                   # Interactive CLI for testing RAG
├── rag_pipeline.py           # Core RAG components (Chroma, Ollama, Tracking)
├── rbac_manager.py           # Hierarchical RBAC management (MySQL)
├── requirements.txt          # Python dependency list
├── thread_manager.py         # Multi-thread isolation & message logging
└── tokenizer_tracker.py      # Token usage counting & summary logic
```

---

## ⚙️ Setup & Installation

### 1. Prerequisites
- **Python 3.10+**
- **MySQL** (Server running with a database named `rag_db`)
- **Ollama** (Running with `llama3.2` and `nomic-embed-text` models)

### 2. Install Dependencies
```bash
python -m venv venv
source venv/bin/activate  # venv\Scripts\activate on Windows
pip install -r requirements.txt
```

### 3. Environment Configuration
Create a `.env` file in the root directory:
```ini
DB_HOST=localhost
DB_PORT=3306
DB_USER=root
DB_PASSWORD=your_password
DB_NAME=rag_db
JWT_SECRET=your_super_secret_key
```

### 4. Running the System

#### **Web API (FastAPI)**
```bash
uvicorn api:app --reload
```
Open [http://127.0.0.1:8000](http://127.0.0.1:8000) to access the system.

#### **Interactive CLI**
```bash
python main.py
```

---

## 🔐 User Roles

| Role | Permissions |
| :--- | :--- |
| **Admin** | View all users, block/unblock accounts, modify token limits, view global usage stats. |
| **Parent** | Create child accounts, upload documents, share specific docs/tags with children. |
| **Child** | Chat with documents provided by parent or uploaded by themselves (if allowed). |

---

## 📝 License
This project is for internal use and development. Ensure you comply with the Llama 3.2 license agreement.

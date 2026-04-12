"""
main.py — Interactive CLI for the local RAG system
Run: python main.py
"""

from rag_pipeline import RAGPipeline


def main():
    print("=" * 60)
    print("  Local RAG  |  Llama 3.2  |  Strict Source Grounding")
    print("=" * 60)
    print("Commands:")
    print("  /add <path>  — ingest a new document at runtime")
    print("  /tokens      — show in-memory session token summary")
    print("  /history     — show last 5 conversation turns")
    print("  /clear       — clear conversation memory")
    print("  /quit        — exit\n")

    rag = RAGPipeline()

    while True:
        try:
            question = input("\nAsk: ").strip()
        except (EOFError, KeyboardInterrupt):
            break

        if not question:
            continue

        if question.lower() in ("/quit", "/exit", "quit", "exit"):
            break

        if question.lower().startswith("/add "):
            path = question[5:].strip()
            try:
                rag.add_document(path, user_id="default_user")
            except Exception as e:
                print(f"Error: {e}")
            continue

        if question.lower() == "/tokens":
            rag.session_summary()
            continue

        if question.lower() == "/history":
            rag.memory.print_history()
            continue

        if question.lower() == "/clear":
            rag.memory.clear()
            print("Conversation memory cleared.")
            continue

        # ── RAG query ─────────────────────────────────────────────────────────
        result = rag.query(question, user_id="default_user")
        u      = result["token_usage"]

        # 1. Record in in-memory tracker
        record = rag.tracker.record(
            prompt_tokens     = u["prompt_tokens"],
            completion_tokens = u["completion_tokens"],
        )

        # 2. Persist to MySQL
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

    # ── End of session ────────────────────────────────────────────────────────
    rag.session_summary()
    rag.close()
    print("Goodbye!")


if __name__ == "__main__":
    main()
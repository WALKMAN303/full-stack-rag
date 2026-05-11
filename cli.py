"""
RAG CLI - Interactive command-line interface
"""

import sys
import json
import argparse
import textwrap
from src.rag_pipeline import RAGSystem, RAGConfig


def print_banner():
    print("""
╔══════════════════════════════════════════════╗
║     🦙  RAG with Ollama — Local & Free       ║
║     Ask questions about YOUR documents       ║
╚══════════════════════════════════════════════╝

""")
    
def print_result(result: dict):
    print("\n" + "-"*60)
    print(f"Answer: \n")

    wrapped = textwrap.fill(result["answer"], width= 70, initial_indent=" ", subsequent_indent=" ")
    print(wrapped)

    if result["sources"]:
        print(f"\n Sources used ({len(result['sources'])}):")
        for i, src in enumerate(result["sources"], 1):
            snippet = src["content"].replace("\n"," ")[:200]
            print(f"  \"{snippet}...\"")
    print("-"*60 + "\n")

def cmd_ingest(args):
    print("Ingesting documents..\n")
    rag = RAGSystem()
    count = rag.ingest(args.dir)

    if count:
        print(f"\n Done {count} chunks stored in vector database.")
        print("You can now run: python cli.py ask")
    else:
        print("\n No documents found.")
        print(f"Add .pdf, .txt, or .md files to: {RAGConfig.DATA_DIR}")

def cmd_ask(args):
    print("loading RAG system....\n")
    rag = RAGSystem()

    try:
        rag.load()
    except RuntimeError as e:
        print(f"{e}")
        print("Run 'python cli.py ingest' first.")
        sys.exit(1)

    if args.question:
        result = rag.ask(args.question)
        print_result(result)

        if args.json:
            print(json.dumps(result, indent=2))
        return
    
    print("Ready! Type your question (or 'exit' to quit)\n")
    while True:
        try:
            question = input("You: ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\n\nGoodbye! ")
            break

        if not question:
            continue
        if question.lower() in ("exit","quit","q"):
            print("Goodbye!")
            break

        result = rag.ask(question)
        print_result(result)

def main():
    print_banner()
    parser = argparse.ArgumentParser(description="RAG CLI with Ollama")
    subparsers = parser.add_subparsers(dest="command")

    p_ingest = subparsers.add_parser("ingest", help="Process documents into vector DB")
    p_ingest.add_argument("--dir", default=None, help="Path to documents directory")

    p_ask = subparsers.add_parser("ask", help="Ask questions about your documents")
    p_ask.add_argument("question", nargs="?",default=None, help="Question to ask")
    p_ask.add_argument("--json", action="store_true", help="Output raw JSON")

    args = parser.parse_args()

    if args.command == "ingest":
        cmd_ingest(args)
    elif args.command == "ask":
        cmd_ask(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
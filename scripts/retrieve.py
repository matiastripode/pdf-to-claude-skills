#!/usr/bin/env python3
"""
Online retrieval: embed a query and return the top-k chunks from the FAISS index.

Usage:
    uv run scripts/retrieve.py "<question>" [--book mobile_system_design] [--top-k 8]

Output (stdout):
    One formatted block per chunk, ready for Claude to read as grounding context.
"""

import argparse
import json
import sys
from pathlib import Path

import faiss
import numpy as np
from sentence_transformers import SentenceTransformer

MODEL_NAME = "nomic-ai/nomic-embed-text-v1.5"
BOOKS_DIR = Path(__file__).parent.parent / "books"
DEFAULT_BOOK = "mobile_system_design"
DEFAULT_TOP_K = 8


def load_index_and_meta(book_dir: Path):
    index_path = book_dir / "index.faiss"
    meta_path = book_dir / "index_meta.jsonl"

    if not index_path.exists():
        print(f"ERROR: index.faiss not found at {index_path}", file=sys.stderr)
        print("Run scripts/ingest.py first.", file=sys.stderr)
        sys.exit(1)

    index = faiss.read_index(str(index_path))

    chunks = []
    with open(meta_path) as f:
        for line in f:
            line = line.strip()
            if line:
                chunks.append(json.loads(line))

    return index, chunks


def retrieve(query: str, book: str, top_k: int) -> list[dict]:
    book_dir = BOOKS_DIR / book
    index, chunks = load_index_and_meta(book_dir)

    model = SentenceTransformer(MODEL_NAME, trust_remote_code=True)
    query_vec = model.encode(
        [f"search_query: {query}"],
        normalize_embeddings=True,
        convert_to_numpy=True,
    ).astype("float32")

    scores, indices = index.search(query_vec, top_k)

    results = []
    for score, idx in zip(scores[0], indices[0]):
        if idx == -1:
            continue
        chunk = chunks[idx].copy()
        chunk["score"] = float(score)
        results.append(chunk)

    return results


def format_results(results: list[dict]) -> str:
    if not results:
        return "No relevant chunks found."

    lines = []
    for r in results:
        chapter = r.get("chapter", "Unknown Chapter")
        section = r.get("section", "")
        page_start = r.get("page_start", "?")
        page_end = r.get("page_end", "?")
        score = r.get("score", 0.0)

        location = chapter
        if section:
            location += f" / {section}"
        pages = f"p.{page_start}" if page_start == page_end else f"pp.{page_start}–{page_end}"

        lines.append(f"[{location} — {pages}] (relevance: {score:.3f})")
        lines.append(r["text"])
        lines.append("---")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Retrieve top-k chunks for a query.")
    parser.add_argument("query", help="The question or query string")
    parser.add_argument("--book", default=DEFAULT_BOOK, help="Book slug (subfolder under books/)")
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, help="Number of chunks to return")
    args = parser.parse_args()

    results = retrieve(args.query, args.book, args.top_k)
    print(format_results(results))


if __name__ == "__main__":
    main()

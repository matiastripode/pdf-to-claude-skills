#!/usr/bin/env python3
"""
Offline ingestion pipeline: PDF → section-aware chunks → FAISS index.

Usage:
    uv run scripts/ingest.py <path/to/book.pdf> [--out-dir <dir>]

Outputs (saved next to the PDF by default):
    index.faiss       — FAISS flat inner-product index
    index_meta.jsonl  — one JSON line per chunk with text + metadata
"""

import argparse
import json
import re
import sys
from pathlib import Path

import faiss
import numpy as np
import pdfplumber
from sentence_transformers import SentenceTransformer
from tqdm import tqdm

MODEL_NAME = "nomic-ai/nomic-embed-text-v1.5"
CHUNK_TOKENS = 600   # target chunk size in whitespace-split tokens
OVERLAP_TOKENS = 100  # sliding-window overlap for fallback chunking
HEADING_RE = re.compile(
    r"^(?:"
    r"(?:Chapter|CHAPTER)\s+\d+"          # "Chapter 1" / "CHAPTER 1"
    r"|(?:\d+\.\d*\s+[A-Z])"             # "2.1 Overview"
    r"|[A-Z][A-Z\s]{4,}$"                # ALL-CAPS lines ≥5 chars
    r")"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _tokens(text: str) -> list[str]:
    return text.split()


def _sliding_window(text: str, size: int = CHUNK_TOKENS, overlap: int = OVERLAP_TOKENS) -> list[str]:
    words = _tokens(text)
    chunks = []
    step = max(1, size - overlap)
    for i in range(0, len(words), step):
        chunk = " ".join(words[i : i + size])
        if chunk.strip():
            chunks.append(chunk)
    return chunks


def _is_heading(line: str) -> bool:
    return bool(HEADING_RE.match(line.strip()))


# ---------------------------------------------------------------------------
# PDF extraction
# ---------------------------------------------------------------------------

def extract_pages(pdf_path: Path) -> list[dict]:
    """Return list of {page_num, text} dicts."""
    pages = []
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(tqdm(pdf.pages, desc="Extracting pages", unit="p")):
            text = page.extract_text() or ""
            pages.append({"page_num": i + 1, "text": text})
    return pages


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

def chunk_pages(pages: list[dict]) -> list[dict]:
    """
    Section-aware chunking: accumulate lines until a new heading is detected,
    then flush as a chunk.  Very long sections fall back to sliding-window.
    """
    chunks = []
    current_chapter = "Unknown"
    current_section = ""
    current_lines: list[str] = []
    page_start = 1
    page_end = 1

    chunk_id = 0

    def flush(page_end_num: int):
        nonlocal chunk_id
        text = " ".join(current_lines).strip()
        if not text:
            return
        # If the accumulated section is too large, sub-chunk with sliding window
        if len(_tokens(text)) > CHUNK_TOKENS * 2:
            for sub in _sliding_window(text):
                chunks.append({
                    "id": chunk_id,
                    "text": sub,
                    "chapter": current_chapter,
                    "section": current_section,
                    "page_start": page_start,
                    "page_end": page_end_num,
                })
                chunk_id += 1
        else:
            chunks.append({
                "id": chunk_id,
                "text": text,
                "chapter": current_chapter,
                "section": current_section,
                "page_start": page_start,
                "page_end": page_end_num,
            })
            chunk_id += 1

    for page in pages:
        pnum = page["page_num"]
        for line in page["text"].splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if _is_heading(stripped):
                flush(pnum)
                current_lines = []
                page_start = pnum
                # Classify heading level
                if re.match(r"(?:Chapter|CHAPTER)\s+\d+", stripped):
                    current_chapter = stripped
                    current_section = ""
                else:
                    current_section = stripped
            else:
                current_lines.append(stripped)
        page_end = pnum

    flush(page_end)
    return chunks


# ---------------------------------------------------------------------------
# Embedding + index
# ---------------------------------------------------------------------------

def embed_chunks(chunks: list[dict], model: SentenceTransformer) -> np.ndarray:
    texts = [f"search_document: {c['text']}" for c in chunks]
    print(f"Embedding {len(texts)} chunks with {MODEL_NAME} …")
    vectors = model.encode(
        texts,
        batch_size=32,
        show_progress_bar=True,
        normalize_embeddings=True,  # cosine via inner product
        convert_to_numpy=True,
    )
    return vectors.astype("float32")


def build_index(vectors: np.ndarray) -> faiss.IndexFlatIP:
    dim = vectors.shape[1]
    index = faiss.IndexFlatIP(dim)
    index.add(vectors)
    return index


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Ingest a PDF into a FAISS index.")
    parser.add_argument("pdf", type=Path, help="Path to the PDF file")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Output directory (defaults to same folder as the PDF)",
    )
    args = parser.parse_args()

    pdf_path: Path = args.pdf.resolve()
    if not pdf_path.exists():
        print(f"ERROR: PDF not found: {pdf_path}", file=sys.stderr)
        sys.exit(1)

    out_dir: Path = (args.out_dir or pdf_path.parent).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    index_path = out_dir / "index.faiss"
    meta_path = out_dir / "index_meta.jsonl"

    # 1. Extract
    print(f"\n=== Extracting text from {pdf_path.name} ===")
    pages = extract_pages(pdf_path)
    print(f"    {len(pages)} pages extracted")

    # 2. Chunk
    print("\n=== Chunking ===")
    chunks = chunk_pages(pages)
    print(f"    {len(chunks)} chunks produced")

    # 3. Embed
    print("\n=== Loading embedding model ===")
    model = SentenceTransformer(MODEL_NAME, trust_remote_code=True)
    vectors = embed_chunks(chunks, model)

    # 4. Index
    print("\n=== Building FAISS index ===")
    index = build_index(vectors)
    faiss.write_index(index, str(index_path))
    print(f"    Saved {index_path}")

    # 5. Metadata
    with open(meta_path, "w") as f:
        for chunk in chunks:
            f.write(json.dumps(chunk, ensure_ascii=False) + "\n")
    print(f"    Saved {meta_path}")

    print(f"\nDone. {len(chunks)} chunks indexed.")


if __name__ == "__main__":
    main()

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
from collections import Counter
from pathlib import Path

import faiss
import numpy as np
import pdfplumber
from sentence_transformers import SentenceTransformer
from tqdm import tqdm

MODEL_NAME = "all-MiniLM-L6-v2"
CHUNK_TOKENS = 600   # target chunk size in whitespace-split tokens
OVERLAP_TOKENS = 100  # sliding-window overlap for fallback chunking

# Regex fallback for books with numbered headings (no font-size info needed)
HEADING_RE = re.compile(
    r"^(?:"
    r"(?:Chapter|CHAPTER)\s+\d+"          # "Chapter 1" / "CHAPTER 1"
    r"|(?:\d+\.\d*\s+[A-Z])"             # "2.1 Overview"
    r"|[A-Z][A-Z\s]{4,}$"                # ALL-CAPS lines ≥5 chars
    r"|(?:\d+\s+[A-Z])"                  # "2 BuildingaNavigationSystem" — top-level chapter
    r")"
)

# Font-size thresholds for heading detection (used when font info is available)
CHAPTER_FONT_SIZE = 24   # size >= this → chapter-level heading
SECTION_FONT_SIZE = 16   # size >= this → section-level heading

PAGE_FOOTER_RE = re.compile(r'^Page \d+ of \d+$')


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


def _is_heading(line: str, font_size: float = 0.0) -> bool:
    stripped = line.strip()
    if '. . .' in stripped:   # TOC dot-leader line — skip
        return False
    if font_size >= SECTION_FONT_SIZE:
        return True
    return bool(HEADING_RE.match(stripped))


# ---------------------------------------------------------------------------
# PDF extraction
# ---------------------------------------------------------------------------

def extract_pages(pdf_path: Path) -> list[dict]:
    """Return list of {page_num, text, line_sizes} dicts.

    line_sizes maps stripped line text → max font size on that line.
    Used by chunk_pages() to detect headings in styled PDFs.
    """
    pages = []
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(tqdm(pdf.pages, desc="Extracting pages", unit="p")):
            text = page.extract_text() or ""

            # Build line_text -> max_font_size mapping from character data
            line_chars: dict[int, list] = {}
            for c in page.chars:
                top = round(c["top"])
                line_chars.setdefault(top, []).append(c)

            line_sizes: dict[str, float] = {}
            for clist in line_chars.values():
                line_text = "".join(c["text"] for c in clist).strip()
                if line_text:
                    line_sizes[line_text] = max(c["size"] for c in clist)

            pages.append({"page_num": i + 1, "text": text, "line_sizes": line_sizes})
    return pages


def find_running_headers(pages: list[dict]) -> set[str]:
    """Lines that appear verbatim on >50% of pages are running headers/footers."""
    counts: Counter = Counter()
    for page in pages:
        for line in page["text"].splitlines():
            stripped = line.strip()
            if stripped:
                counts[stripped] += 1
    threshold = len(pages) * 0.5
    return {line for line, count in counts.items() if count > threshold}


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

def chunk_pages(pages: list[dict]) -> list[dict]:
    """
    Section-aware chunking: accumulate lines until a new heading is detected,
    then flush as a chunk.  Very long sections fall back to sliding-window.

    Heading detection uses font size (primary, for styled PDFs) with a regex
    fallback (for text-heavy PDFs with numbered section headings).
    """
    chunks = []
    current_chapter = "Unknown"
    current_section = ""
    current_lines: list[str] = []
    page_start = 1
    page_end = 1

    chunk_id = 0
    skip_lines = find_running_headers(pages)

    def flush(page_end_num: int):
        nonlocal chunk_id
        text = " ".join(current_lines).strip()
        if not text:
            return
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
        line_sizes = page.get("line_sizes", {})

        for line in page["text"].splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped in skip_lines:
                continue
            if PAGE_FOOTER_RE.match(stripped):
                continue

            font_size = line_sizes.get(stripped, 0.0)

            if _is_heading(stripped, font_size):
                flush(pnum)
                current_lines = []
                page_start = pnum

                # Classify heading level
                if font_size >= CHAPTER_FONT_SIZE:
                    current_chapter = stripped
                    current_section = ""
                elif re.match(r"(?:Chapter|CHAPTER)\s+\d+", stripped):
                    current_chapter = stripped
                    current_section = ""
                elif re.match(r'^\d+\s+[A-Z]', stripped) and '.' not in stripped.split()[0]:
                    current_chapter = stripped
                    current_section = ""
                else:
                    current_section = stripped
                    m = re.match(r'^(\d+)\.', stripped)
                    if m:
                        current_chapter = f"Chapter {m.group(1)}"
            else:
                current_lines.append(stripped)
        page_end = pnum

    flush(page_end)
    return chunks


# ---------------------------------------------------------------------------
# Embedding + index
# ---------------------------------------------------------------------------

def embed_chunks(chunks: list[dict], model: SentenceTransformer) -> np.ndarray:
    texts = [c["text"] for c in chunks]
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
    model = SentenceTransformer(MODEL_NAME)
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

# pdf-to-claude-skills

Turn any PDF book into a grounded Claude Code skill. Ingest a PDF locally, build a semantic search index, then ask questions via a slash command — answers are cited directly from the source material, no hallucinations.

---

## Quick Start

```bash
# 1. Clone and set up
git clone <repo-url>
cd pdf-to-claude-skills
./setup.sh

# 2. Add a book and create its skill
./create-skill-from-book /path/to/my-book.pdf

# 3. Restart Claude Code, then ask
/my-book what does this book say about X?
```

---

## Installation

### Prerequisites

- Python 3.12+
- [uv](https://github.com/astral-sh/uv) (`brew install uv` on macOS)
- [Claude Code](https://claude.ai/code) CLI

### Setup

```bash
./setup.sh
```

This installs all Python dependencies via `uv` and registers every skill in `skills/` as a Claude Code slash command.

If you haven't cloned yet, you can pass the repo URL directly:

```bash
./setup.sh <repo-url>
```

Restart Claude Code after running the script for new skills to appear.

---

## Adding a Book

```bash
./create-skill-from-book <path/to/book.pdf>
```

This single command:
1. Copies the PDF into `books/<slug>/`
2. Ingests it — extracts text, chunks by section, embeds with `all-MiniLM-L6-v2`, builds a FAISS index
3. Generates `skills/<slug>.md` — the Claude Code slash command prompt
4. Registers the skill with Claude Code

### Options

```bash
./create-skill-from-book book.pdf --skill-name my-book --title "My Book: Full Title"
```

| Flag | Default | Description |
|---|---|---|
| `--skill-name` | derived from filename | Slug used for the folder and slash command name |
| `--title` | derived from filename | Human-readable book title shown in the skill prompt |

After the command finishes, restart Claude Code and the new skill is live:

```
/my-book <your question>
```

---

## Usage

Invoke any registered skill by name in Claude Code:

```
/swiftui-architecture what's the best pattern for a large SwiftUI app?
/mobile-system-design how do I handle offline sync?
/my-book explain the main argument of chapter 3
```

Claude runs the retrieval script, reads the top-k chunks, and answers with citations like `[Chapter 6 / Section 6.5 — p.137]`.

---

## How It Works

The system has two phases: an **offline ingestion pipeline** (run once per book) and an **online retrieval loop** (run on every question).

```
┌─────────────────────────────────────────────────────────────┐
│                    OFFLINE  (ingest.py)                     │
│                                                             │
│  PDF file                                                   │
│     │                                                       │
│     ▼                                                       │
│  pdfplumber ──► raw text per page                           │
│     │                                                       │
│     ▼                                                       │
│  chunk_pages()                                              │
│  ├─ _is_heading()  detect section boundaries               │
│  ├─ flush()        emit chunk with chapter/section/page     │
│  └─ sliding window for oversized sections                   │
│     │                                                       │
│     ▼                                                       │
│  SentenceTransformer.encode()  (batch, normalised)          │
│     │                                                       │
│     ▼                                                       │
│  FAISS IndexFlatIP  ◄──────────────────────────────────┐   │
│  index.faiss                                           │   │
│  index_meta.jsonl  (text + chapter + section + pages)  │   │
└────────────────────────────────────────────────────────┼───┘
                                                         │
┌────────────────────────────────────────────────────────┼───┐
│                    ONLINE  (retrieve.py)               │   │
│                                                        │   │
│  User question (string)                                │   │
│     │                                                  │   │
│     ▼                                                  │   │
│  SentenceTransformer.encode()  (single query)          │   │
│     │                                                  │   │
│     ▼                                                  │   │
│  index.search(query_vec, top_k) ───────────────────────┘   │
│     │                                                       │
│     ▼                                                       │
│  Ranked chunks  [chapter / section — pp.NN] score: 0.xx    │
│     │                                                       │
│     └──► stdout  (Claude reads this as grounding context)  │
└─────────────────────────────────────────────────────────────┘
```

### Chunking strategy

Heading detection uses font size (primary, for styled PDFs) with a regex fallback for text-heavy PDFs with numbered headings. Sections longer than 1,200 tokens fall back to a 600-token sliding window with 100-token overlap.

---

## Project Layout

```
pdf-to-claude-skills/
├── setup.sh                    # One-step setup: install deps + register skills
├── create-skill-from-book      # Add a new book and generate its skill
├── scripts/
│   ├── ingest.py               # Offline pipeline: PDF → FAISS index
│   └── retrieve.py             # Online retrieval: query → ranked chunks
├── skills/
│   ├── mobile-system-design.md # /mobile-system-design slash command
│   └── swiftui-architecture.md # /swiftui-architecture slash command
├── books/
│   ├── mobile_system_design/   # PDF + index.faiss + index_meta.jsonl
│   └── swiftui-architecture/   # PDF + index.faiss + index_meta.jsonl
└── pyproject.toml
```

---

## Tech Stack

| Layer | Technology |
|---|---|
| PDF extraction | [pdfplumber](https://github.com/jsvine/pdfplumber) |
| Embeddings | [sentence-transformers](https://www.sbert.net/) — `all-MiniLM-L6-v2` |
| Vector index | [FAISS](https://github.com/facebookresearch/faiss) (flat inner-product, cosine similarity) |
| Numerics | NumPy |
| Runtime / packaging | [uv](https://github.com/astral-sh/uv) + Python 3.12 |
| Claude integration | Claude Code slash command skill (`.md` file in `skills/`) |

---

## Verifying Index Quality

```bash
uv run python -c "
import json
from collections import Counter
with open('books/mobile_system_design/index_meta.jsonl') as f:
    chunks = [json.loads(l) for l in f if l.strip()]
print('Total chunks:', len(chunks))
print()
print('Chapter distribution:')
for ch, n in Counter(c['chapter'] for c in chunks).most_common():
    print(f'  {n:3d}  {ch}')
print()
print('Dot-leader artifacts:', sum(1 for c in chunks if '. . .' in c['section']))
print('Unknown chapters:', sum(1 for c in chunks if c['chapter'] == 'Unknown'))
"
```

Expected: zero dot-leader artifacts, at most 1–2 Unknown chapters (cover/TOC pages).

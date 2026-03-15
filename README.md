# pdf-to-claude-skills

Turn any PDF book into a grounded Claude Code skill. Ingest a PDF offline, build a semantic search index, then invoke a slash command in Claude Code to get answers cited directly from the source material — no hallucinations, no general-knowledge guessing.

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

## Architecture

The system has two phases: an **offline ingestion pipeline** (run once per book) and an **online retrieval loop** (run every time you ask a question).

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

### Key component interactions

```
Claude Code (skill invoked)
        │
        │  1. runs Bash tool
        ▼
retrieve.py  ──── loads ────►  index.faiss
        │                      index_meta.jsonl
        │  2. top-k chunks
        ▼
Claude reads chunks
        │
        │  3. answers with citations
        ▼
User  ◄── [Chapter N / Section X — p.NN]
```

### Chunking strategy

```
extract_pages()
    │
    ├─► pdfplumber character data → line_sizes {line_text: max_font_size}
    └─► page text (line-by-line)

find_running_headers()
    │
    └─► lines on >50% of pages → auto-detected skip set (running headers/footers)

chunk_pages()
    │
    ├─► skip: running headers, "Page X of Y" footers, blank lines
    │
    ├─► _is_heading(line, font_size)?
    │       PRIMARY:  font_size ≥ 16pt  → YES (works for any styled PDF)
    │       FALLBACK: HEADING_RE match  → YES (numbered headings, e.g. "2.1 Overview")
    │       TOC line: contains ". . ."  → NO  (always skip)
    │
    ├─► heading classification
    │       font_size ≥ 24pt            → chapter-level heading
    │       "Chapter N" / "N Title"     → chapter-level heading
    │       "N.M Title"                 → section-level, derive chapter from N prefix
    │       anything else               → section-level heading
    │
    └─► buffer > 1200 tokens?
            YES → sliding window sub-chunks (600 tokens, 100 overlap)
            NO  → emit as single chunk with {chapter, section, page_start, page_end}
```

---

## Project Layout

```
pdf-to-claude-skills/
├── scripts/
│   ├── ingest.py               # Offline pipeline: PDF → FAISS index
│   └── retrieve.py             # Online retrieval: query → ranked chunks
├── skills/
│   ├── mobile-system-design.md # /mobile-system-design slash command
│   └── swiftui-architecture.md # /swiftui-architecture slash command
├── books/
│   ├── mobile_system_design/   # 519 pages → 377 chunks
│   │   ├── mobile_system_design.pdf
│   │   ├── index.faiss
│   │   └── index_meta.jsonl
│   └── SwiftUI-App-Architecture/  # 58 pages → 19 chunks
│       ├── SwiftUI-App-Architecture.pdf
│       ├── index.faiss
│       └── index_meta.jsonl
├── setup-skills.sh             # Registers skills as Claude Code slash commands
└── pyproject.toml
```

---

## Installation

### Prerequisites

- Python 3.12+
- [uv](https://github.com/astral-sh/uv) (`brew install uv` on macOS)
- [Claude Code](https://claude.ai/code) CLI

### Setup

```bash
git clone <repo-url>
cd pdf-to-claude-skills
uv sync
./setup-skills.sh
```

- `uv sync` creates the virtualenv and installs all dependencies from `pyproject.toml`
- `setup-skills.sh` symlinks every file in `skills/` into `~/.claude/commands/`, registering them as Claude Code slash commands

Restart Claude Code after running the script for new skills to appear.

---

## Usage

### 1. Add a book

Drop your PDF into `books/<book-slug>/`:

```bash
mkdir -p books/my_book
cp /path/to/my_book.pdf books/my_book/
```

### 2. Ingest (offline, one-time)

```bash
uv run scripts/ingest.py books/my_book/my_book.pdf
```

This produces `books/my_book/index.faiss` and `books/my_book/index_meta.jsonl`.

Re-run any time you want to rebuild the index (e.g. after changing chunking logic).

### 3. Retrieve (standalone CLI)

```bash
uv run scripts/retrieve.py "how do I design a modular architecture?" --top-k 5
# defaults to mobile_system_design book

uv run scripts/retrieve.py "dependency injection patterns" --book my_book --top-k 8
```

Output format:
```
[Chapter 8 / 8.1 SomeSection — pp.187–188] (relevance: 0.548)
... chunk text ...
---
```

### 4. Use via Claude Code skill

In Claude Code, invoke the skill by name:

```
/mobile-system-design how do I handle offline sync in a mobile app?
/swiftui-architecture what's the best architecture pattern for a large SwiftUI app?
```

Claude will automatically run the retrieval script, read the chunks, and answer with citations like `[Chapter 6 / Section 6.5 — p.137]`.

### 5. Add a skill for a new book

1. Create `skills/<your-book>.md` following the same structure as `skills/mobile-system-design.md`. Update:
   - The system prompt (describe the book's domain)
   - The `--book` argument in the Bash command (must match your `books/<slug>` folder name)

2. Register it with Claude Code:

```bash
./setup-skills.sh
```

3. Restart Claude Code. The new `/your-book` slash command will be available.

---

## Verifying index quality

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

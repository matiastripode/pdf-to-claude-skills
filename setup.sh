#!/usr/bin/env bash
# Full setup: optional clone + install deps + register skills as Claude Code slash commands.
#
# Usage:
#   ./setup.sh                  # already cloned — install deps and register skills
#   ./setup.sh <repo-url>       # clone first, then install deps and register skills

set -euo pipefail

REPO_URL="${1:-}"

# ── 1. Clone (optional) ────────────────────────────────────────────────────────
if [ -n "$REPO_URL" ]; then
    REPO_DIR="pdf-to-claude-skills"
    echo "Cloning $REPO_URL → $REPO_DIR ..."
    git clone "$REPO_URL" "$REPO_DIR"
    cd "$REPO_DIR"
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# ── 2. Install Python dependencies ────────────────────────────────────────────
echo "Installing dependencies with uv ..."
cd "$SCRIPT_DIR"
uv sync
echo "  ✓ dependencies installed"

# ── 3. Register skills as Claude Code slash commands ──────────────────────────
SKILLS_DIR="$SCRIPT_DIR/skills"
COMMANDS_DIR="$HOME/.claude/commands"
mkdir -p "$COMMANDS_DIR"

echo ""
echo "Registering skills → $COMMANDS_DIR"
for skill_file in "$SKILLS_DIR"/*.md; do
    [ -e "$skill_file" ] || continue   # skip if glob matched nothing
    skill_name="$(basename "$skill_file")"
    target="$COMMANDS_DIR/$skill_name"

    if [ -L "$target" ]; then
        echo "  ✓ /${skill_name%.md} (already linked)"
    elif [ -e "$target" ]; then
        echo "  ! /${skill_name%.md} — $target already exists (not a symlink, skipping)"
    else
        ln -s "$skill_file" "$target"
        echo "  + /${skill_name%.md} (linked)"
    fi
done

echo ""
echo "Setup complete. Restart Claude Code for skills to take effect."

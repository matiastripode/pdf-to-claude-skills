#!/usr/bin/env bash
# Register all skills in this repo as Claude Code slash commands.
# Run once after cloning, and again whenever you add a new skill file.
#
# Usage: ./setup-skills.sh

set -euo pipefail

SKILLS_DIR="$(cd "$(dirname "$0")/skills" && pwd)"
COMMANDS_DIR="$HOME/.claude/commands"

mkdir -p "$COMMANDS_DIR"

echo "Registering skills from $SKILLS_DIR → $COMMANDS_DIR"
echo ""

for skill_file in "$SKILLS_DIR"/*.md; do
    skill_name="$(basename "$skill_file")"
    target="$COMMANDS_DIR/$skill_name"

    if [ -L "$target" ]; then
        echo "  ✓ $skill_name (already linked)"
    elif [ -e "$target" ]; then
        echo "  ! $skill_name — file already exists at $target (not a symlink, skipping)"
    else
        ln -s "$skill_file" "$target"
        echo "  + $skill_name (linked)"
    fi
done

echo ""
echo "Done. Restart Claude Code for new skills to take effect."

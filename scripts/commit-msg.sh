#!/bin/sh
# Source of .git/hooks/commit-msg. Install: cp scripts/commit-msg.sh .git/hooks/commit-msg
# Strips the same forms that gates/check_attribution.py rejects (18 Nov 2026): a Co-Authored-By
# trailer naming Claude or Anthropic, an @anthropic.com address, "Generated with Claude" or
# "Generated with [Claude Code", and a claude.ai/ or claude.com/ link. The bare words stay.
grep -viE '^[[:space:]]*co-authored-by:.*(claude|anthropic)|@anthropic\.com|generated with \[?claude|claude\.(ai|com)/' "$1" > "$1.tmp"
mv "$1.tmp" "$1"

#!/bin/zsh
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
exec python3 -B "$HOME/.skills-manager/skills/ben-a2b2-daily-report/scripts/daily_board.py" --open

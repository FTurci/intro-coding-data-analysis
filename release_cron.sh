#!/bin/bash
# Run by launchd (uk.ac.bristol.fturci.course-release) every Friday at 14:00.
# Extra arguments are passed to release_week.py, e.g. `release_cron.sh --dry-run` to test.
# launchd does not read the shell profile, so the environment the render needs is set here.

export PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export QUARTO_PYTHON="$HOME/.pyenv/versions/3.11.1/bin/python"

here="$(cd "$(dirname "$0")" && pwd)"
logdir="$HOME/Library/Logs/course-release"
mkdir -p "$logdir"
log="$logdir/$(date +%Y-%m-%d_%H%M).log"

/opt/homebrew/bin/python3 "$here/release_week.py" --scheduled "$@" >"$log" 2>&1
status=$?

summary="$(head -1 "$log")"
if [ $status -eq 0 ]; then
    title="Course release OK"
else
    title="Course release FAILED"
    summary="$(tail -1 "$log")"
fi
osascript -e "display notification \"${summary//\"/\'} — log: $(basename "$log")\" with title \"$title\"" || true
exit $status

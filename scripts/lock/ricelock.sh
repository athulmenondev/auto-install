#!/usr/bin/env bash
# ricelock.sh - wrapper around the animated locker.
#   * caches a blurred wallpaper so locking is instant
#   * pauses dunst while locked
#   * falls back to the old i3lock script if the locker fails to start
set -u

DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [ -n "${RICELOCK_WALL:-}" ]; then
    WALL="$RICELOCK_WALL"
elif [ -f /usr/share/backgrounds/custom/wallpaper.jpg ]; then
    WALL=/usr/share/backgrounds/custom/wallpaper.jpg   # same art as the greeter
else
    WALL="$HOME/Pictures/wallpaper.jpg"
fi
CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/ricelock"
CACHE="$CACHE_DIR/wall.png"

mkdir -p "$CACHE_DIR"

if [ ! -f "$CACHE" ] || { [ -f "$WALL" ] && [ "$WALL" -nt "$CACHE" ]; }; then
    if command -v convert >/dev/null 2>&1 && [ -f "$WALL" ]; then
        convert "$WALL" -resize 2560x1440^ -gravity center \
            -extent 2560x1440 -blur 0x18 "$CACHE" 2>/dev/null \
            || cp -f "$WALL" "$CACHE"
    elif [ -f "$WALL" ]; then
        cp -f "$WALL" "$CACHE"
    fi
fi

export RICELOCK_WALL="$CACHE"

if command -v dunstctl >/dev/null 2>&1; then
    dunstctl set-paused true >/dev/null 2>&1 || true
fi

resume_notifications() {
    if command -v dunstctl >/dev/null 2>&1; then
        dunstctl set-paused false >/dev/null 2>&1 || true
    fi
}
trap resume_notifications EXIT

MODE="${1:-}"
/usr/bin/python3 "$DIR/ricelock.py" "$@"
rc=$?

# Reset the X screen-saver timer so xss-lock doesn't immediately re-lock.
if [ "$rc" -eq 0 ] && command -v xset >/dev/null 2>&1; then
    xset s reset >/dev/null 2>&1 || true
fi

# Never leave the session unlocked because of a crash/missing dependency.
if [ "$rc" -ne 0 ] && [ "$MODE" != "--preview" ]; then
    echo "ricelock: locker failed (rc=$rc); falling back to i3lock" >&2
    if [ -x "$DIR/custom_lock.sh" ]; then
        "$DIR/custom_lock.sh" || true
    else
        "$HOME/Files/Scripts/custom_lock.sh" || true
    fi
fi

exit "$rc"

SOUND_FILE="${NOTIFY_SOUND_FILE:-$HOME/Sounds/pikachu.mp3}"
if command -v mpv >/dev/null 2>&1 && [ -f "$SOUND_FILE" ]; then
  mpv --no-video --really-quiet "$SOUND_FILE" >/dev/null 2>&1 &
fi

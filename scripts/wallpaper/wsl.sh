#!/bin/bash

# ----------------------------------------

# Minimal Live Wallpaper Switcher (llw only)

# ----------------------------------------

# --- ENVIRONMENT ---

export DISPLAY=:0
export XAUTHORITY="$HOME/.Xauthority"
export DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u)/bus"
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

# --- CONFIG ---

dir="$HOME/Pictures/wallpapers/live/"
rofi_theme="$HOME/.config/rofi/themes/wallpaper-theme.rasi"

# --- VALIDATION ---

cd "$dir" || { echo "Wallpaper directory not found"; exit 1; }

# --- FUNCTIONS ---

generate_rofi_list() {
for f in *; do
[[ -f "$f" ]] && printf "%s\n" "$f"
done
}

is_video() {
case "$1" in
*.mp4|*.mkv|*.webm|*.gif) return 0 ;;
*) return 1 ;;
esac
}

stop_wallpaper() {
llw --send-stop 2>/dev/null
}

apply_live_wallpaper() {
local file="$1"

```
stop_wallpaper
llw --video "$file" &
```

}

# --- MAIN ---

chosen=$(generate_rofi_list | rofi -dmenu -p "Live Wallpaper" -theme "$rofi_theme")
[ -z "$chosen" ] && exit 0

full_path="$dir$chosen"

if is_video "$full_path"; then
apply_live_wallpaper "$full_path"
else
echo "Not a supported video/GIF file"
exit 1
fi

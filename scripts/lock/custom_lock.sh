#!/bin/bash

pkill -x i3lock
sleep 0.1


# Path to original wallpaper
#WALL="${LOCK_WALLPAPER:-$HOME/Pictures/wallpaper.jpg}"
WALL="${LOCK_WALLPAPER:-$HOME/Pictures/wallpaper.jpg}"
BLURRED="/tmp/i3lock_blurred.png"

# Load pywal colors (BASH compatible)
. ~/.cache/wal/colors.sh

# Transparent
BLANK='#00000000'

# Pywal colors
TEXT="$color10"
WRONG="$color1"
HIGHLIGHT="$color4"

# Custom fonts
#TIME_FONT="Ace of Swords 3D Italic"
TIME_FONT="911 Porscha:style=Regular"
DATE_FONT="Google Sans:style=Bold"
# Create blurred wallpaper once (cache; regenerate only if wallpaper is newer)
if [ ! -f "$BLURRED" ] || [ "$WALL" -nt "$BLURRED" ]; then
  convert "$WALL" -resize 1920x1080^ -gravity center -extent 1920x1080 -blur 0x8 "$BLURRED"
fi

# Run i3lock
i3lock \
-i "$BLURRED" \
--insidever-color=$BLANK \
--ringver-color=$BLANK \
\
--insidewrong-color=$BLANK \
--ringwrong-color=$BLANK \
\
--inside-color=$BLANK \
--ring-color=$BLANK \
--line-color=$BLANK \
--separator-color=$BLANK \
\
--verif-color=$TEXT \
--wrong-color=$WRONG \
--time-color=$TEXT \
--date-color=$TEXT \
--layout-color=$TEXT \
--keyhl-color=$HIGHLIGHT \
--bshl-color=$WRONG \
\
--clock \
--time-font="$TIME_FONT" \
--date-font="$DATE_FONT" \
--time-size=150 \
--date-size=30 \
--time-str="%H:%M:%S" \
--date-str=$"%A, %d %b" \
--greeter-text="${LOCK_GREETER_TEXT:-__DISPLAY_NAME__}" \
--greeter-color=$TEXT \
--greeter-size=35 \
--greeter-pos="tx:0:20"
-n


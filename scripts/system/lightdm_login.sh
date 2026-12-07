#!/bin/bash

export HOME=__HOME__
export DISPLAY=:0
export XAUTHORITY=__HOME__/.Xauthority
export DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/1000/bus"
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

WALL="$HOME/Pictures/wallpaper.jpg"

if [ -f "$WALL" ]; then
    wal -i "$WALL"
    xrdb -merge "$HOME/.cache/wal/colors.Xresources"
fi


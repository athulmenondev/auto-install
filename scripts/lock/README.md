# ricelock — animated i3/X11 lock screen

A custom X11 locker that mirrors the nody-greeter `custom` theme:

- drifting, blurred wallpaper (cached at `~/.cache/ricelock/wall.png`)
- twinkling star field
- analogue clock + Anurati calendar + host label
- login card with avatar, password entry, unlock fade, error shake
- PAM authentication (service `login`)

## Dependencies

```bash
sudo apt install python3-pam
# libs already present: python3-gi, python3-gi-cairo, libgtk-3, libwebkit not needed
```

The wrapper automatically falls back to `~/Files/Scripts/custom_lock.sh`
(i3lock) if anything fails, so you should never be left unlocked.

## Preview safely (no grab, any password unlocks, 25 s auto-exit)

```bash
~/Files/Scripts/ricelock/ricelock.sh --preview
# type 'fail' to see the error/shake, Esc to exit
```

## Manual test (real lock, real PAM)

```bash
~/Files/Scripts/ricelock/ricelock.sh
```

If you get locked out: switch to a TTY (`Ctrl+Alt+F3`), log in, and run
`pkill -f ricelock.py`.

## Wire into i3

`~/.config/i3/config`:

```ini
# suspend/idle lock (xss-lock)
exec --no-startup-id xss-lock --transfer-sleep-lock -- __HOME__/Files/Scripts/ricelock/ricelock.sh

# manual lock
bindsym $mod+Shift+z exec --no-startup-id __HOME__/Files/Scripts/ricelock/ricelock.sh
```

Keep a second, known-good binding as an emergency fallback:

```ini
bindsym $mod+Shift+Alt+z exec --no-startup-id ~/Files/Scripts/custom_lock.sh
```

## Files

| File | Purpose |
|---|---|
| `ricelock.py` | the locker (GTK3 + Cairo + PAM) |
| `ricelock.sh` | cache wallpaper, pause dunst, fallback to i3lock |
| `backup/` | pre-rice copies of `custom_lock.sh`, `i3lock_cyberpunk.sh`, i3 config |

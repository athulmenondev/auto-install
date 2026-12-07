# auto-install

Personal Linux desktop bootstrap repo (i3 + X11) for restoring a Debian `forky/sid`-style setup on a fresh machine.

## What it includes
- User config: i3, i3blocks, picom, alacritty, rofi, dunst, GTK 3/4 settings
- Shell/session dotfiles: `.zshrc`, `.profile`, `.xinitrc`, `.xprofile`, `.Xresources`
- Helper scripts: lock/ricelock, wallpaper selector helpers, i3 helper scripts, machine-specific scripts (opt-in)
- System templates (opt-in, sudo): LightDM + nody-greeter config/theme, Plymouth `cuts_alt` theme
- One default wallpaper only (`assets/wallpapers/default/wallpaper.jpg`)

## Usage
Preview first (no changes):
```bash
./install.sh --dry-run
```

Apply interactively:
```bash
./install.sh
```

Run from anywhere:
```bash
bash /path/to/auto-install/install.sh --dry-run
```

## Notes
- The installer backs up existing targets to `~/.auto-install-backup-<timestamp>/` before overwriting.
- Hardcoded `/home/athul` paths/user values are templated to the target `$HOME` / `$USER` during install.
- **Wallpapers:** only a default wallpaper is shipped. Add your wallpapers to `~/Pictures/wallpapers/` (and live wallpapers to `~/Pictures/wallpapers/live/`) after install.
- **Machine-specific scripts:** `monitor_setup.sh` and `sudoComannds.sh` are opt-in. Review them after install.
  - `sudoComannds.sh` contains `echo "<YOUR_PASSWORD>" | sudo -S ...` placeholder; replace `<YOUR_PASSWORD>` or use a sudoers rule.
- **Themes/icons/cursors not bundled:** install system-wide to `/usr/share/themes/`, `/usr/share/icons/` (cursors also under icons), or per-user in `~/.themes/` / `~/.icons/`.
- **nody-greeter:** config is included; install/enable `nody-greeter` + LightDM yourself as needed.
- **Plymouth/GRUB:** Plymouth theme install is optional; GRUB is not edited automatically.

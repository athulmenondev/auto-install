#!/usr/bin/env bash
set -Eeuo pipefail

# auto-install bootstrapper
# Usage: ./install.sh [--dry-run] [--yes] [--help]

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$SCRIPT_DIR"
TIMESTAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP_DIR="${HOME}/.auto-install-backup-${TIMESTAMP}"
LOG_DIR="${HOME}/.local/state/auto-install"
LOG_FILE="${LOG_DIR}/install-${TIMESTAMP}.log"

DRY_RUN=0
ASSUME_YES=0

# module defaults (1=on 0=off)
MOD_PACKAGES=1
MOD_DOTFILES=1
MOD_CONFIGS=1
MOD_SCRIPTS=1
MOD_WALLPAPER=1
MOD_GTK=1
MOD_LIGHTDM=0
MOD_PLYMOUTH=0
MOD_MACHINE=0

# templating values
TARGET_USER="${USER:-$(id -un)}"
TARGET_HOME="${HOME}"
DISPLAY_NAME_DEFAULT="$TARGET_USER"
DEVICE_NAME_DEFAULT="$(hostnamectl --pretty 2>/dev/null || hostname 2>/dev/null || echo "$TARGET_USER-laptop")"
DISPLAY_NAME=""
DEVICE_NAME=""

# package manager
PKG_MGR=""

# colors
if [[ -t 1 ]]; then
  C_RESET=$'\033[0m' C_BOLD=$'\033[1m' C_DIM=$'\033[2m'
  C_RED=$'\033[31m' C_GREEN=$'\033[32m' C_YELLOW=$'\033[33m' C_BLUE=$'\033[34m' C_CYAN=$'\033[36m'
else
  C_RESET='' C_BOLD='' C_DIM='' C_RED='' C_GREEN='' C_YELLOW='' C_BLUE='' C_CYAN=''
fi

usage() {
  cat <<EOF
Usage: ./install.sh [options]

Options:
  --dry-run    Preview planned actions only (no changes made)
  --yes        Accept default module selections/prompts where safe (still asks before sudo system actions)
  --help       Show this help

Run from anywhere:
  bash /path/to/auto-install/install.sh --dry-run
EOF
}

log() { printf '%s\n' "$*" | tee -a "$LOG_FILE" >/dev/null; }
info() { printf '%b[INFO]%b %s\n' "$C_CYAN" "$C_RESET" "$*"; log "[INFO] $*"; }
ok()   { printf '%b[ OK ]%b %s\n' "$C_GREEN" "$C_RESET" "$*"; log "[OK] $*"; }
warn() { printf '%b[WARN]%b %s\n' "$C_YELLOW" "$C_RESET" "$*"; log "[WARN] $*"; }
err()  { printf '%b[ERR ]%b %s\n' "$C_RED" "$C_RESET" "$*" >&2; log "[ERR] $*"; }
die()  { err "$*"; exit 1; }
section() { printf '\n%b== %s ==%b\n' "$C_BOLD" "$*" "$C_RESET"; log "== $* =="; }

run() {
  # run a command (or print it in dry-run)
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '%b[DRY ]%b %s\n' "$C_YELLOW" "$C_RESET" "$(printf '%q ' "$@")"
    log "[DRY] $(printf '%q ' "$@")"
    return 0
  fi
  printf '%b[RUN ]%b %s\n' "$C_BLUE" "$C_RESET" "$(printf '%q ' "$@")"
  log "[RUN] $(printf '%q ' "$@")"
  "$@"
}

run_shell() {
  # run a shell snippet (for pipelines/redirections) - shown in dry-run
  local desc="$1"; shift
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '%b[DRY ]%b %s\n' "$C_YELLOW" "$C_RESET" "$desc"
    log "[DRY] $desc"
    return 0
  fi
  printf '%b[RUN ]%b %s\n' "$C_BLUE" "$C_RESET" "$desc"
  log "[RUN] $desc"
  bash -c "$1"
}

confirm() {
  local prompt="$1" default="${2:-N}" reply
  local suffix="[y/N]"; [[ "$default" == "Y" ]] && suffix="[Y/n]"
  if [[ $ASSUME_YES -eq 1 && "$default" == "Y" ]]; then
    info "$prompt $suffix -> yes (--yes)"
    return 0
  fi
  if [[ ! -t 0 ]]; then
    [[ "$default" == "Y" ]]
    return
  fi
  read -r -p "$prompt $suffix " reply || true
  reply="${reply:-$default}"
  [[ "$reply" =~ ^[Yy]$ ]]
}

prompt_text() {
  local prompt="$1" default="$2" reply
  if [[ $ASSUME_YES -eq 1 || ! -t 0 ]]; then
    printf '%s' "$default"
    return 0
  fi
  read -r -p "$prompt [$default]: " reply || true
  printf '%s' "${reply:-$default}"
}

need_cmd() { command -v "$1" >/dev/null 2>&1; }

ensure_log() {
  mkdir -p "$LOG_DIR"
  touch "$LOG_FILE"
}

detect_pkg_mgr() {
  if need_cmd apt-get; then PKG_MGR="apt"
  elif need_cmd pacman; then PKG_MGR="pacman"
  elif need_cmd brew; then PKG_MGR="brew"
  else PKG_MGR="unknown"; fi
}


# ------------------------- package management -------------------------
# Package names are best-effort mappings. Missing packages are reported, not fatal.
PKG_COMMON=(i3 i3blocks rofi dunst picom feh alacritty xss-lock dex xclip imagemagick x11-xserver-utils python3 git curl)
PKG_APT=(i3 i3blocks rofi dunst picom feh alacritty xss-lock dex xclip imagemagick x11-xserver-utils python3 python3-gi gir1.2-gtk-3.0 brightnessctl pulseaudio-utils network-manager fonts-noto-color-emoji)
PKG_PACMAN=(i3-wm i3blocks rofi dunst picom feh alacritty xss-lock dex xclip imagemagick xorg-xrandr xorg-xset python python-gobject gtk3 brightnessctl pulseaudio networkmanager noto-fonts-emoji)
PKG_BREW=(python)

pkg_installed() {
  local pkg="$1"
  case "$PKG_MGR" in
    apt) dpkg -s "$pkg" >/dev/null 2>&1 ;;
    pacman) pacman -Qi "$pkg" >/dev/null 2>&1 ;;
    brew) brew list "$pkg" >/dev/null 2>&1 ;;
    *) return 1 ;;
  esac
}

check_packages() {
  section "Package/dependency check ($PKG_MGR)"
  local pkgs=()
  case "$PKG_MGR" in
    apt) pkgs=("${PKG_APT[@]}") ;;
    pacman) pkgs=("${PKG_PACMAN[@]}") ;;
    brew) pkgs=("${PKG_BREW[@]}") ;;
    *) warn "No supported package manager detected (apt/pacman/brew). Skipping package checks."; return 0 ;;
  esac

  local missing=() p
  for p in "${pkgs[@]}"; do
    if pkg_installed "$p"; then
      printf '  %b✓%b %s\n' "$C_GREEN" "$C_RESET" "$p"
    else
      printf '  %b✗%b %s (missing)\n' "$C_RED" "$C_RESET" "$p"
      missing+=("$p")
    fi
  done

  # font/tool hints (not all are packaged consistently)
  printf '\n'
  for p in wal i3lock convert xrandr pactl playerctl mpv dmenu; do
    if need_cmd "$p"; then printf '  %b✓%b command: %s\n' "$C_GREEN" "$C_RESET" "$p"; else printf '  %b!%b command missing: %s\n' "$C_YELLOW" "$C_RESET" "$p"; fi
  done

  if ((${#missing[@]} == 0)); then
    ok "All mapped packages appear installed."
    return 0
  fi

  warn "Missing packages (${#missing[@]}): ${missing[*]}"
  if [[ $DRY_RUN -eq 1 ]]; then
    info "Dry-run: would offer to install missing packages."
    return 0
  fi
  if ! confirm "Install missing packages now using $PKG_MGR?" "N"; then
    warn "Skipped package installation. You can install them manually and re-run."
    return 0
  fi

  case "$PKG_MGR" in
    apt)
      run sudo apt-get update
      run sudo apt-get install -y "${missing[@]}" || warn "Some apt packages failed to install. Review output and install manually."
      ;;
    pacman)
      run sudo pacman -Syu --needed --noconfirm "${missing[@]}" || warn "Some pacman packages failed to install. Review output and install manually."
      ;;
    brew)
      run brew install "${missing[@]}" || warn "Some brew packages failed to install. Review output and install manually."
      ;;
  esac
}

# ------------------------- templating / rendering -------------------------
is_text_file() {
  # heuristic: treat as text if no NUL bytes in first 8KB
  local f="$1"
  python3 - "$f" <<'PY'
import sys
p = sys.argv[1]
b = open(p, 'rb').read(8192)
sys.exit(0 if b'\x00' not in b else 1)
PY
}

render_file() {
  # Render template tokens to a temp/output file; copy bytes for binary files.
  local src="$1" dst="$2"
  mkdir -p "$(dirname "$dst")"
  if ! is_text_file "$src"; then
    cp -a "$src" "$dst"
    return 0
  fi
  python3 - "$src" "$dst" "$TARGET_HOME" "$TARGET_USER" "$DISPLAY_NAME" "$DEVICE_NAME" <<'PY'
import sys, pathlib
src, dst, home, user, display, device = sys.argv[1:7]
s = pathlib.Path(src).read_text(errors='surrogateescape')
repls = {
    '__HOME__': home,
    '__USER__': user,
    '__DISPLAY_NAME__': display,
    '__DEVICE_NAME__': device,
}
for k, v in repls.items():
    s = s.replace(k, v)
pathlib.Path(dst).write_text(s, errors='surrogateescape')
PY
}

show_diff() {
  local src="$1" target="$2" label="$3"
  local rendered
  rendered="$(mktemp)"
  render_file "$src" "$rendered"
  if [[ -e "$target" ]]; then
    if ! is_text_file "$src"; then
      if cmp -s "$target" "$rendered"; then
        info "No changes (binary): $target"
      else
        printf '%b[DIFF]%b %s (binary differs)\n' "$C_YELLOW" "$C_RESET" "$target"
      fi
    elif diff -u --label "current:$target" --label "new:$label" "$target" "$rendered" >/tmp/auto-install-diff.$$ 2>&1; then
      info "No changes: $target"
    else
      printf '%b[DIFF]%b %s\n' "$C_YELLOW" "$C_RESET" "$target"
      sed -n '1,120p' /tmp/auto-install-diff.$$
      local lines
      lines=$(wc -l < /tmp/auto-install-diff.$$ || echo 0)
      if [[ "$lines" -gt 120 ]]; then printf '  ... (%s more lines)\n' "$((lines-120))"; fi
    fi
    rm -f /tmp/auto-install-diff.$$ || true
  else
    printf '%b[NEW ]%b %s (from %s)\n' "$C_GREEN" "$C_RESET" "$target" "$label"
  fi
  rm -f "$rendered"
}

backup_path() {
  local target="$1"
  [[ -e "$target" || -L "$target" ]] || return 0
  local rel="${target#/}"
  local dest="$BACKUP_DIR/$rel"
  mkdir -p "$(dirname "$dest")"
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '%b[DRY ]%b backup %s -> %s\n' "$C_YELLOW" "$C_RESET" "$target" "$dest"
    return 0
  fi
  cp -a "$target" "$dest"
  log "[BACKUP] $target -> $dest"
}

install_rendered_file() {
  local src="$1" target="$2" mode="${3:-0644}"
  local label="${src#$REPO_ROOT/}"
  show_diff "$src" "$target" "$label"
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '%b[DRY ]%b install %s -> %s (mode %s)\n' "$C_YELLOW" "$C_RESET" "$label" "$target" "$mode"
    return 0
  fi
  backup_path "$target"
  mkdir -p "$(dirname "$target")"
  local tmp
  tmp="$(mktemp)"
  render_file "$src" "$tmp"
  install -m "$mode" "$tmp" "$target"
  rm -f "$tmp"
  ok "Installed $target"
}

copy_file_raw() {
  # copy binary/non-templated file
  local src="$1" target="$2" mode="${3:-0644}"
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '%b[DRY ]%b copy %s -> %s (mode %s)\n' "$C_YELLOW" "$C_RESET" "${src#$REPO_ROOT/}" "$target" "$mode"
    return 0
  fi
  backup_path "$target"
  mkdir -p "$(dirname "$target")"
  install -m "$mode" "$src" "$target"
  ok "Copied $target"
}

ensure_dir() {
  local dir="$1" mode="${2:-0755}"
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '%b[DRY ]%b mkdir -p %s (mode %s)\n' "$C_YELLOW" "$C_RESET" "$dir" "$mode"
    return 0
  fi
  mkdir -p "$dir"
  chmod "$mode" "$dir"
}


# ------------------------- modules -------------------------
print_plan_header() {
  section "Plan"
  printf '  Repo root:      %s\n' "$REPO_ROOT"
  printf '  Target user:    %s\n' "$TARGET_USER"
  printf '  Target home:    %s\n' "$TARGET_HOME"
  printf '  Display name:   %s\n' "$DISPLAY_NAME"
  printf '  Device name:    %s\n' "$DEVICE_NAME"
  printf '  Backup dir:     %s\n' "$BACKUP_DIR"
  printf '  Package mgr:    %s\n' "$PKG_MGR"
  printf '  Mode:           %s\n' "$( [[ $DRY_RUN -eq 1 ]] && echo DRY-RUN || echo APPLY )"
  printf '\n  Modules:\n'
  printf '    [%s] Core packages & fonts check\n' "$( [[ $MOD_PACKAGES -eq 1 ]] && echo x || echo ' ' )"
  printf '    [%s] Shell dotfiles (.zshrc/.profile/.xinitrc/.xprofile/.Xresources)\n' "$( [[ $MOD_DOTFILES -eq 1 ]] && echo x || echo ' ' )"
  printf '    [%s] User .config (i3, picom, alacritty, rofi, dunst, gtk-3.0/4.0)\n' "$( [[ $MOD_CONFIGS -eq 1 ]] && echo x || echo ' ' )"
  printf '    [%s] Helper scripts + default wallpaper wiring (~/Files/Scripts, ~/Pictures)\n' "$( [[ $MOD_SCRIPTS -eq 1 ]] && echo x || echo ' ' )"
  printf '    [%s] Default wallpaper only (~/Pictures/wallpaper.jpg)\n' "$( [[ $MOD_WALLPAPER -eq 1 ]] && echo x || echo ' ' )"
  printf '    [%s] GTK settings refresh note (themes/icons/cursors installed manually)\n' "$( [[ $MOD_GTK -eq 1 ]] && echo x || echo ' ' )"
  printf '    [%s] LightDM + nody-greeter (system, sudo)\n' "$( [[ $MOD_LIGHTDM -eq 1 ]] && echo x || echo ' ' )"
  printf '    [%s] Plymouth cuts_alt theme (system, sudo)\n' "$( [[ $MOD_PLYMOUTH -eq 1 ]] && echo x || echo ' ' )"
  printf '    [%s] Machine-specific scripts (monitor_setup, sudoComannds) [opt-in]\n' "$( [[ $MOD_MACHINE -eq 1 ]] && echo x || echo ' ' )"
}

choose_modules() {
  section "Module selection"
  if [[ ! -t 0 ]]; then
    info "Non-interactive shell: using defaults."
    return 0
  fi
  echo "Select modules to apply (Y/n = default on, y/N = default off):"
  if confirm "  Core packages & fonts check?" "Y"; then MOD_PACKAGES=1; else MOD_PACKAGES=0; fi
  if confirm "  Shell dotfiles?" "Y"; then MOD_DOTFILES=1; else MOD_DOTFILES=0; fi
  if confirm "  User .config (i3/picom/alacritty/rofi/dunst/gtk)?" "Y"; then MOD_CONFIGS=1; else MOD_CONFIGS=0; fi
  if confirm "  Helper scripts to ~/Files/Scripts?" "Y"; then MOD_SCRIPTS=1; else MOD_SCRIPTS=0; fi
  if confirm "  Install default wallpaper to ~/Pictures/wallpaper.jpg?" "Y"; then MOD_WALLPAPER=1; else MOD_WALLPAPER=0; fi
  if confirm "  GTK settings module (applies gtk-3.0/4.0 ini files)?" "Y"; then MOD_GTK=1; else MOD_GTK=0; fi
  if confirm "  LightDM + nody-greeter system config (sudo)?" "N"; then MOD_LIGHTDM=1; else MOD_LIGHTDM=0; fi
  if confirm "  Plymouth cuts_alt theme (sudo)?" "N"; then MOD_PLYMOUTH=1; else MOD_PLYMOUTH=0; fi
  if confirm "  Machine-specific scripts (monitor_setup, sudoComannds)?" "N"; then MOD_MACHINE=1; else MOD_MACHINE=0; fi
}

collect_identity() {
  section "Personalization"
  DISPLAY_NAME="$(prompt_text "Display name for lock/greeter" "$DISPLAY_NAME_DEFAULT")"
  DEVICE_NAME="$(prompt_text "Device label for greeter (e.g. 'Athuls Laptop')" "$DEVICE_NAME_DEFAULT")"
  info "Using DISPLAY_NAME='$DISPLAY_NAME', DEVICE_NAME='$DEVICE_NAME'"
}

module_dotfiles() {
  section "Module: shell dotfiles"
  install_rendered_file "$REPO_ROOT/config/user/dotfiles/.zshrc" "$TARGET_HOME/.zshrc" 0644
  install_rendered_file "$REPO_ROOT/config/user/dotfiles/.profile" "$TARGET_HOME/.profile" 0644
  install_rendered_file "$REPO_ROOT/config/user/dotfiles/.xinitrc" "$TARGET_HOME/.xinitrc" 0755
  install_rendered_file "$REPO_ROOT/config/user/dotfiles/.xprofile" "$TARGET_HOME/.xprofile" 0644
  if [[ -f "$REPO_ROOT/config/user/dotfiles/.Xresources" ]]; then
    install_rendered_file "$REPO_ROOT/config/user/dotfiles/.Xresources" "$TARGET_HOME/.Xresources" 0644
  fi
}

module_configs() {
  section "Module: user .config"
  local f
  # i3
  ensure_dir "$TARGET_HOME/.config/i3/sh" 0755
  install_rendered_file "$REPO_ROOT/config/user/.config/i3/config" "$TARGET_HOME/.config/i3/config" 0644
  install_rendered_file "$REPO_ROOT/config/user/.config/i3/i3blocks.conf" "$TARGET_HOME/.config/i3/i3blocks.conf" 0644
  for f in "$REPO_ROOT"/config/user/.config/i3/sh/*; do
    [[ -f "$f" ]] || continue
    install_rendered_file "$f" "$TARGET_HOME/.config/i3/sh/$(basename "$f")" 0755
  done

  # picom
  ensure_dir "$TARGET_HOME/.config/picom" 0755
  install_rendered_file "$REPO_ROOT/config/user/.config/picom/picom.conf" "$TARGET_HOME/.config/picom/picom.conf" 0644
  [[ -f "$REPO_ROOT/config/user/.config/picom/picom-animations.conf" ]] && \
    install_rendered_file "$REPO_ROOT/config/user/.config/picom/picom-animations.conf" "$TARGET_HOME/.config/picom/picom-animations.conf" 0644

  # alacritty
  ensure_dir "$TARGET_HOME/.config/alacritty" 0755
  for f in "$REPO_ROOT"/config/user/.config/alacritty/*.toml; do
    [[ -f "$f" ]] || continue
    install_rendered_file "$f" "$TARGET_HOME/.config/alacritty/$(basename "$f")" 0644
  done

  # rofi
  ensure_dir "$TARGET_HOME/.config/rofi/themes" 0755
  ensure_dir "$TARGET_HOME/.config/rofi/template" 0755
  install_rendered_file "$REPO_ROOT/config/user/.config/rofi/config.rasi" "$TARGET_HOME/.config/rofi/config.rasi" 0644
  for f in "$REPO_ROOT"/config/user/.config/rofi/themes/*; do [[ -f "$f" ]] && install_rendered_file "$f" "$TARGET_HOME/.config/rofi/themes/$(basename "$f")" 0644; done
  for f in "$REPO_ROOT"/config/user/.config/rofi/template/*; do [[ -f "$f" ]] && install_rendered_file "$f" "$TARGET_HOME/.config/rofi/template/$(basename "$f")" 0644; done

  # dunst
  ensure_dir "$TARGET_HOME/.config/dunst" 0755
  install_rendered_file "$REPO_ROOT/config/user/.config/dunst/dunstrc" "$TARGET_HOME/.config/dunst/dunstrc" 0644

  # gtk
  ensure_dir "$TARGET_HOME/.config/gtk-3.0" 0755
  ensure_dir "$TARGET_HOME/.config/gtk-4.0" 0755
  for f in settings.ini gtk.css colors.css; do
    [[ -f "$REPO_ROOT/config/user/.config/gtk-3.0/$f" ]] && install_rendered_file "$REPO_ROOT/config/user/.config/gtk-3.0/$f" "$TARGET_HOME/.config/gtk-3.0/$f" 0644
  done
  for f in settings.ini gtk.css colors.css; do
    [[ -f "$REPO_ROOT/config/user/.config/gtk-4.0/$f" ]] && install_rendered_file "$REPO_ROOT/config/user/.config/gtk-4.0/$f" "$TARGET_HOME/.config/gtk-4.0/$f" 0644
  done
}

module_scripts() {
  section "Module: helper scripts"
  local dest="$TARGET_HOME/Files/Scripts"
  ensure_dir "$dest" 0755
  ensure_dir "$dest/ricelock" 0755

  # lock scripts
  install_rendered_file "$REPO_ROOT/scripts/lock/custom_lock.sh" "$dest/custom_lock.sh" 0755
  install_rendered_file "$REPO_ROOT/scripts/lock/ricelock.sh" "$dest/ricelock/ricelock.sh" 0755
  install_rendered_file "$REPO_ROOT/scripts/lock/ricelock.py" "$dest/ricelock/ricelock.py" 0755
  install_rendered_file "$REPO_ROOT/scripts/lock/README.md" "$dest/ricelock/README.md" 0644
  install_rendered_file "$REPO_ROOT/scripts/lock/pam_auth.c" "$dest/ricelock/pam_auth.c" 0644

  # wallpaper scripts
  install_rendered_file "$REPO_ROOT/scripts/wallpaper/wsh.sh" "$dest/wsh.sh" 0755
  install_rendered_file "$REPO_ROOT/scripts/wallpaper/wsl.sh" "$dest/wsl.sh" 0755
  install_rendered_file "$REPO_ROOT/scripts/wallpaper/post_wsh.sh" "$dest/post_wsh.sh" 0755
  install_rendered_file "$REPO_ROOT/scripts/wallpaper/wall.sh" "$dest/wall.sh" 0755
  install_rendered_file "$REPO_ROOT/scripts/wallpaper/wallpaper_selector.sh" "$dest/wallpaper_selector.sh" 0755
  install_rendered_file "$REPO_ROOT/scripts/wallpaper/pywall-chrome.sh" "$dest/pywall-chrome.sh" 0755

  # general scripts
  install_rendered_file "$REPO_ROOT/scripts/system/shutdown_menu.sh" "$dest/shutdown_menu.sh" 0755
  install_rendered_file "$REPO_ROOT/scripts/system/notify_sound.sh" "$dest/notify_sound.sh" 0755
  install_rendered_file "$REPO_ROOT/scripts/system/bluetooth_bat.sh" "$dest/bluetooth_bat.sh" 0755
  install_rendered_file "$REPO_ROOT/scripts/system/cpu_bar.sh" "$dest/cpu_bar.sh" 0755
  install_rendered_file "$REPO_ROOT/scripts/system/myfetch.sh" "$dest/myfetch.sh" 0755
  install_rendered_file "$REPO_ROOT/scripts/system/lightdm_login.sh" "$dest/lightdm_login.sh" 0755

  # convenience symlink expected by ricelock README old path? no, keep layout stable
  info "Scripts installed to $dest"
  warn "Review scripts after install for machine-specific commands (monitor layout, battery, sound paths)."
}

module_machine_scripts() {
  section "Module: machine-specific scripts (opt-in)"
  local dest="$TARGET_HOME/Files/Scripts"
  ensure_dir "$dest" 0755
  install_rendered_file "$REPO_ROOT/scripts/system/monitor_setup.sh" "$dest/monitor_setup.sh" 0755
  install_rendered_file "$REPO_ROOT/scripts/system/sudoComannds.sh" "$dest/sudoComannds.sh" 0755
  warn "monitor_setup.sh contains hardcoded display names (HDMI-1/eDP-1). Verify with: xrandr --query"
  warn "sudoComannds.sh contains a placeholder <YOUR_PASSWORD> for a piped sudo command."
  warn "Edit $dest/sudoComannds.sh and replace <YOUR_PASSWORD> with your actual password, OR (recommended) use a sudoers rule for that specific command instead."
}

module_wallpaper() {
  section "Module: default wallpaper"
  ensure_dir "$TARGET_HOME/Pictures/wallpapers" 0755
  ensure_dir "$TARGET_HOME/Pictures/wallpapers/live" 0755
  copy_file_raw "$REPO_ROOT/assets/wallpapers/default/wallpaper.jpg" "$TARGET_HOME/Pictures/wallpaper.jpg" 0644
  # also place a copy where web-greeter branding expects if user runs system module later? no, system module handles /usr/share.
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '%b[DRY ]%b create wallpaper placeholder note at %s\n' "$C_YELLOW" "$C_RESET" "$TARGET_HOME/Pictures/wallpapers/README.txt"
  else
    cat > "$TARGET_HOME/Pictures/wallpapers/README.txt" <<'EOF'
Add your wallpapers to this folder.
- Static wallpapers: ~/Pictures/wallpapers/
- Live wallpapers (for wsl.sh/llw): ~/Pictures/wallpapers/live/
The main lock/login wallpaper used by this setup is ~/Pictures/wallpaper.jpg.
EOF
    ok "Created $TARGET_HOME/Pictures/wallpapers/README.txt"
  fi
}

confirm_sudo() {
  local prompt="$1"
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '%b[DRY ]%b would ask sudo confirmation: %s\n' "$C_YELLOW" "$C_RESET" "$prompt"
    return 0
  fi
  confirm "$prompt" "N"
}

sudo_copy_rendered() {
  local src="$1" target="$2" mode="$3"
  local label="${src#$REPO_ROOT/}"
  info "System file: $label -> $target"
  show_diff "$src" "$target" "$label"
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '%b[DRY ]%b sudo install %s -> %s (%s)\n' "$C_YELLOW" "$C_RESET" "$label" "$target" "$mode"
    return 0
  fi
  # backup existing (readable)
  if [[ -e "$target" || -L "$target" ]]; then
    local rel="${target#/}"
    local dest="$BACKUP_DIR/$rel"
    mkdir -p "$(dirname "$dest")"
    sudo cp -a "$target" "$dest" 2>/dev/null || cp -a "$target" "$dest" 2>/dev/null || warn "Could not backup $target"
    log "[BACKUP] $target -> $dest"
  fi
  local tmp
  tmp="$(mktemp)"
  render_file "$src" "$tmp"
  sudo install -D -m "$mode" "$tmp" "$target"
  rm -f "$tmp"
  ok "Installed (system) $target"
}

sudo_copy_raw() {
  local src="$1" target="$2" mode="$3"
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '%b[DRY ]%b sudo install %s -> %s (%s)\n' "$C_YELLOW" "$C_RESET" "${src#$REPO_ROOT/}" "$target" "$mode"
    return 0
  fi
  if [[ -e "$target" || -L "$target" ]]; then
    local rel="${target#/}"
    local dest="$BACKUP_DIR/$rel"
    mkdir -p "$(dirname "$dest")"
    sudo cp -a "$target" "$dest" 2>/dev/null || true
  fi
  sudo install -D -m "$mode" "$src" "$target"
  ok "Installed (system) $target"
}

module_lightdm() {
  section "Module: LightDM + nody-greeter (system)"
  warn "This module writes to /etc/lightdm and /usr/share/web-greeter/themes. It uses sudo."
  echo "Planned actions:"
  echo "  - Install /etc/lightdm/conf.d/00-keyboard.conf"
  echo "  - Install /etc/lightdm/conf.d/50-greeter.conf (greeter-session=nody-greeter, user-session=i3)"
  echo "  - Install /etc/lightdm/conf.d/50-wal.conf (commented template)"
  echo "  - Install /etc/lightdm/web-greeter.yml (theme=custom, branding paths)"
  echo "  - Install /usr/share/web-greeter/themes/custom/* (sanitized name/device)"
  echo "  - Install /usr/share/backgrounds/custom/wallpaper.jpg"
  echo "  - No service restart is performed automatically."

  if ! confirm_sudo "Proceed with LightDM/nody-greeter system file installation?"; then
    warn "Skipped LightDM module."
    return 0
  fi

  # ensure packages hint
  if [[ "$PKG_MGR" == "apt" ]]; then
    if ! dpkg -s lightdm >/dev/null 2>&1; then warn "lightdm package not detected. Install it first (apt install lightdm)."; fi
    if ! dpkg -s nody-greeter >/dev/null 2>&1 && ! dpkg -s web-greeter >/dev/null 2>&1; then warn "nody-greeter/web-greeter package not detected. Install nody-greeter (or web-greeter) before using this config."; fi
  fi

  sudo_copy_rendered "$REPO_ROOT/system/lightdm/conf.d/00-keyboard.conf" "/etc/lightdm/lightdm.conf.d/00-keyboard.conf" 0644
  sudo_copy_rendered "$REPO_ROOT/system/lightdm/conf.d/50-greeter.conf" "/etc/lightdm/lightdm.conf.d/50-greeter.conf" 0644
  sudo_copy_rendered "$REPO_ROOT/system/lightdm/conf.d/50-wal.conf" "/etc/lightdm/lightdm.conf.d/50-wal.conf" 0644
  sudo_copy_rendered "$REPO_ROOT/system/lightdm/web-greeter.yml" "/etc/lightdm/web-greeter.yml" 0644

  # theme files
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '%b[DRY ]%b sudo mkdir -p /usr/share/web-greeter/themes/custom/{font,wallpapers}\n' "$C_YELLOW" "$C_RESET"
  else
    sudo mkdir -p /usr/share/web-greeter/themes/custom/font /usr/share/web-greeter/themes/custom/wallpapers
  fi
  sudo_copy_rendered "$REPO_ROOT/system/web-greeter/themes/custom/index.html" "/usr/share/web-greeter/themes/custom/index.html" 0644
  sudo_copy_raw "$REPO_ROOT/system/web-greeter/themes/custom/index.yml" "/usr/share/web-greeter/themes/custom/index.yml" 0644
  sudo_copy_raw "$REPO_ROOT/system/web-greeter/themes/custom/power_button.png" "/usr/share/web-greeter/themes/custom/power_button.png" 0644
  sudo_copy_raw "$REPO_ROOT/system/web-greeter/themes/custom/avatar.png" "/usr/share/web-greeter/themes/custom/avatar.png" 0644
  # font(s)
  local f
  for f in "$REPO_ROOT"/system/web-greeter/themes/custom/font/*; do
    [[ -f "$f" ]] || continue
    sudo_copy_raw "$f" "/usr/share/web-greeter/themes/custom/font/$(basename "$f")" 0644
  done
  # theme wallpaper (default only)
  if [[ -f "$REPO_ROOT/system/web-greeter/themes/custom/wallpapers/default.jpg" ]]; then
    sudo_copy_raw "$REPO_ROOT/system/web-greeter/themes/custom/wallpapers/default.jpg" "/usr/share/web-greeter/themes/custom/wallpapers/default.jpg" 0644
  fi

  # branding background
  if [[ $DRY_RUN -eq 1 ]]; then
    printf '%b[DRY ]%b sudo install default wallpaper -> /usr/share/backgrounds/custom/wallpaper.jpg\n' "$C_YELLOW" "$C_RESET"
  else
    sudo mkdir -p /usr/share/backgrounds/custom
    sudo install -D -m 0644 "$REPO_ROOT/assets/wallpapers/default/wallpaper.jpg" /usr/share/backgrounds/custom/wallpaper.jpg
    ok "Installed /usr/share/backgrounds/custom/wallpaper.jpg"
  fi

  warn "LightDM files installed. To apply: review config, then restart LightDM/display manager manually when ready (e.g. 'sudo systemctl restart lightdm' from a TTY)."
}

module_plymouth() {
  section "Module: Plymouth cuts_alt theme (system)"
  warn "This module writes to /usr/share/plymouth/themes and may run update-initramfs/update-alternatives. It uses sudo."
  echo "Planned actions:"
  echo "  - Copy cuts_alt theme to /usr/share/plymouth/themes/cuts_alt/"
  echo "  - (optional) register as plymouth alternative and set default"
  echo "  - (optional) run update-initramfs -u"
  echo "  - GRUB is NOT edited automatically (manual note shown at end)."

  if ! confirm_sudo "Proceed with Plymouth cuts_alt installation?"; then
    warn "Skipped Plymouth module."
    return 0
  fi

  if [[ $DRY_RUN -eq 1 ]]; then
    printf '%b[DRY ]%b sudo mkdir -p /usr/share/plymouth/themes/cuts_alt\n' "$C_YELLOW" "$C_RESET"
    printf '%b[DRY ]%b sudo cp theme files -> /usr/share/plymouth/themes/cuts_alt/\n' "$C_YELLOW" "$C_RESET"
  else
    sudo mkdir -p /usr/share/plymouth/themes/cuts_alt
    local f
    for f in "$REPO_ROOT"/system/plymouth/cuts_alt/*; do
      [[ -f "$f" ]] || continue
      sudo install -D -m 0644 "$f" "/usr/share/plymouth/themes/cuts_alt/$(basename "$f")"
    done
    ok "Copied cuts_alt theme files."
  fi

  if confirm_sudo "Register/set cuts_alt as default Plymouth theme (update-alternatives + plymouth-set-default-theme)?"; then
    if [[ $DRY_RUN -eq 1 ]]; then
      printf '%b[DRY ]%b sudo update-alternatives --install /usr/share/plymouth/themes/default.plymouth default.plymouth /usr/share/plymouth/themes/cuts_alt/cuts_alt.plymouth 100\n' "$C_YELLOW" "$C_RESET"
      printf '%b[DRY ]%b sudo update-alternatives --set default.plymouth /usr/share/plymouth/themes/cuts_alt/cuts_alt.plymouth\n' "$C_YELLOW" "$C_RESET"
      printf '%b[DRY ]%b sudo plymouth-set-default-theme -R cuts_alt (or update-initramfs -u)\n' "$C_YELLOW" "$C_RESET"
    else
      if need_cmd update-alternatives; then
        sudo update-alternatives --install /usr/share/plymouth/themes/default.plymouth default.plymouth /usr/share/plymouth/themes/cuts_alt/cuts_alt.plymouth 100 || warn "update-alternatives install failed."
        sudo update-alternatives --set default.plymouth /usr/share/plymouth/themes/cuts_alt/cuts_alt.plymouth || warn "update-alternatives set failed."
      fi
      if need_cmd plymouth-set-default-theme; then
        sudo plymouth-set-default-theme -R cuts_alt || warn "plymouth-set-default-theme -R failed; try 'sudo update-initramfs -u' manually."
      elif need_cmd update-initramfs; then
        if confirm_sudo "Run 'sudo update-initramfs -u' now?"; then
          sudo update-initramfs -u || warn "update-initramfs failed."
        fi
      else
        warn "No plymouth-set-default-theme/update-initramfs found. Apply theme manually for your distro."
      fi
    fi
  fi
}

final_notes() {
  section "Post-install notes"
  cat <<'EOF'
1) WALLPAPERS (manual, by design)
   - Default wallpaper installed: ~/Pictures/wallpaper.jpg
   - Add your own wallpapers to:  ~/Pictures/wallpapers/
   - Add live wallpapers (optional, for wsl.sh/llw) to: ~/Pictures/wallpapers/live/
   - After adding wallpapers, run your selector: ~/Files/Scripts/wsh.sh

2) MACHINE-SPECIFIC SCRIPTS (review required)
   - ~/Files/Scripts/monitor_setup.sh : check display names (xrandr --query) and layout.
   - ~/Files/Scripts/sudoComannds.sh   : contains a placeholder password command:
       echo "<YOUR_PASSWORD>" | sudo -S tlp setcharge 40 80
     Replace <YOUR_PASSWORD> with your actual password to make it work as written,
     OR (recommended) replace this with a sudoers rule for the specific tlp command.
   - These scripts are opt-in; only installed if you selected the "Machine-specific" module.

3) GTK THEME / ICONS / CURSORS (install manually, system-wide)
   The GTK settings reference: Win11-Fantasy-Dark (theme), Papirus-Dark (icons),
   Future-cyan-cursors (cursor). This repo does NOT bundle them.
   Copy/install them system-wide to:
     - Themes:  /usr/share/themes/<Theme-Name>/
     - Icons:   /usr/share/icons/<Icon-Name>/
     - Cursors: /usr/share/icons/<Cursor-Name>/   (cursor themes live under icons)
   Per-user alternative (no sudo): ~/.themes/ and ~/.icons/
   After installing, re-select with lxappearance/gtk settings or keep the provided gtk-3.0/settings.ini.

4) GREETER (nody-greeter)
   - This repo keeps nody-greeter config (greeter-session=nody-greeter).
   - Make sure nody-greeter is installed and LightDM is your display manager.
   - Greeter identity (name/device) was templated during install.

5) PLYMOUTH / GRUB
   - If you installed the Plymouth module, verify with: plymouth-set-default-theme
   - GRUB theme/splash was NOT auto-edited. If you use a GRUB theme, update /etc/default/grub manually
     (GRUB_THEME=...) and run: sudo update-grub (or grub-mkconfig), after confirming paths.

6) OPTIONAL DEPENDENCIES to review
   - pywal (`wal`) for color/wallpaper workflows, i3lock/imagemagick for lock screen,
     i3blocks contrib scripts under /usr/share/i3blocks/, nm-applet, dex, brightnessctl, pactl.
   - ricelock.py may require python3-gi/cairo; pam_auth.c can be compiled if you use the PAM helper:
       gcc -O2 -o ~/Files/Scripts/ricelock/pam_auth ~/Files/Scripts/ricelock/pam_auth.c -lpam -lpam_misc
EOF
  printf '\nBackup location (for overwritten files): %s\n' "$BACKUP_DIR"
  printf 'Log: %s\n' "$LOG_FILE"
}

main() {
  local arg
  for arg in "$@"; do
    case "$arg" in
      --dry-run) DRY_RUN=1 ;;
      --yes) ASSUME_YES=1 ;;
      --help|-h) usage; exit 0 ;;
      *) die "Unknown argument: $arg (use --help)" ;;
    esac
  done

  ensure_log
  detect_pkg_mgr
  collect_identity
  choose_modules
  print_plan_header

  section "Preview / confirmation"
  if [[ $DRY_RUN -eq 0 ]]; then
    if ! confirm "Proceed with the plan above?" "Y"; then
      warn "Aborted by user. No changes made."
      exit 0
    fi
  else
    info "Dry-run mode: no files will be changed, no packages installed, no sudo commands executed."
  fi

  # User-space modules
  if [[ $MOD_PACKAGES -eq 1 ]]; then check_packages; fi
  if [[ $MOD_DOTFILES -eq 1 ]]; then module_dotfiles; fi
  if [[ $MOD_CONFIGS -eq 1 ]]; then module_configs; fi
  if [[ $MOD_SCRIPTS -eq 1 ]]; then module_scripts; fi
  if [[ $MOD_MACHINE -eq 1 ]]; then module_machine_scripts; fi
  if [[ $MOD_WALLPAPER -eq 1 ]]; then module_wallpaper; fi

  # System-space modules (explicit sudo confirmation inside)
  if [[ $MOD_LIGHTDM -eq 1 ]]; then module_lightdm; fi
  if [[ $MOD_PLYMOUTH -eq 1 ]]; then module_plymouth; fi

  final_notes

  if [[ $DRY_RUN -eq 1 ]]; then
    ok "Dry-run complete. Re-run without --dry-run to apply."
  else
    ok "Install complete. Log out/in or restart i3 to pick up changes."
  fi
}

main "$@"

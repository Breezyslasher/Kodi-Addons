#!/bin/bash
# Container entrypoint for x86_64 (Debian image, see libreelec/docker.sh).
#
# Valve only ships Steam Link for x86_64 Linux on Flathub, and that build needs
# a display server, which LibreELEC does not have once Kodi is stopped. So this
# installs the Flathub app and runs it inside 'cage', a single-window Wayland
# kiosk compositor that drives the screen directly over DRM/KMS (with
# XWayland for X11 clients). PulseAudio is started on the ALSA device Kodi
# was using.
#
# cage refuses to run as root, so Steam Link runs as the unprivileged user
# 'steamlink': seatd (root) hands it the DRM and input devices, PulseAudio
# (root) owns the sound card, and the user joins the host groups of the GPU
# render node and other devices it opens itself.
#
# Status lines (###STATUS / ###ACTION) are read by steamlink.py and run.sh, as
# on the Raspberry Pi path.
#
# STEAMLINK_HEADLESS_TEST=<seconds> is for CI only: it skips stopping Kodi,
# renders off-screen and stops Steam Link after that many seconds.
set -e

# 'docker stop' (cancelling the launch in Kodi) sends SIGTERM to this script,
# PID 1 of the container, which ignores it unless trapped.
trap 'echo "Stopped"; exit 143' TERM

APP=com.valvesoftware.SteamLink
UPDATED=''
RUN_USER=steamlink
USER_HOME=/data/home

echo "###STATUS(104):Preparing to start SteamLink"

export DEBIAN_FRONTEND=noninteractive
export HOME=/data

chmod +x $HOME/bin/*.sh $HOME/bin/*.py

# --- Dependencies -----------------------------------------------------------
echo "APT::Get::Assume-Yes \"true\";" > /etc/apt/apt.conf.d/90assumeyes

deps='ca-certificates flatpak cage seatd xwayland dbus pulseaudio python3-pil python3-numpy'

missing_deps=''
for dep in $deps; do
  dpkg-query -W -f='${Status}' "$dep" 2>/dev/null | grep -q 'install ok installed' || missing_deps="$missing_deps $dep"
done

if [ -n "$missing_deps" ]; then
  echo "###STATUS(105):Installing SteamLink dependencies"
  apt-get update
  apt-get --no-install-recommends install $missing_deps
fi

# --- Steam Link (Flathub) ---------------------------------------------------
# flatpak prints its progress as one line per update ('Installing 2/6… ███ 45%
# 12.3 MB/s') when its output is not a terminal (this container has a tty, so
# pipe it). Turn those into ###PROGRESS(percent):text for the Kodi dialog.
# (--noninteractive would print no progress at all; -y answers its questions.)
flatpak_progress() {
  local line overall last=''
  while IFS= read -r line; do
    # 'Installing 2/6… ███ 45%', or just 'Installing… ███ 45%' for one item
    if [[ "$line" =~ ^(Installing|Updating)(\ ([0-9]+)/([0-9]+))?.*\ ([0-9]+)% ]]; then
      local verb=${BASH_REMATCH[1]} n=${BASH_REMATCH[3]:-1} m=${BASH_REMATCH[4]:-1} pct=${BASH_REMATCH[5]}
      overall=$(( ((n - 1) * 100 + pct) / m ))
      if [ "$overall" != "$last" ]; then
        last=$overall
        if [ "$m" -gt 1 ]; then
          echo "###PROGRESS($overall):$verb $n of $m ($pct%)"
        else
          echo "###PROGRESS($overall):$verb ($pct%)"
        fi
      fi
    else
      echo "$line"
    fi
  done
}
run_flatpak() {
  flatpak "$@" 2>&1 | flatpak_progress
  return "${PIPESTATUS[0]}"
}

# Only touch the network when needed: remote-add downloads the .flatpakrepo
# file even when the remote exists.
if ! flatpak remotes --system --columns=name | grep -qx flathub; then
  flatpak remote-add --system --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
fi

# How often to look for a Steam Link update (add-on setting, written by run.sh):
# 0 = every launch, otherwise every that many days. Checking needs the network
# and takes a while, so by default it happens once a day.
UPDATE_DAYS="$(head -n 1 /data/.update-check 2>/dev/null || true)"
[[ "$UPDATE_DAYS" =~ ^[0-9]+$ ]] || UPDATE_DAYS=1
UPDATE_STAMP=/data/.steamlink-updated
LAST_UPDATE="$(head -n 1 "$UPDATE_STAMP" 2>/dev/null || true)"
[[ "$LAST_UPDATE" =~ ^[0-9]+$ ]] || LAST_UPDATE=0
NOW="$(date +%s)"

if ! flatpak info --system "$APP" >/dev/null 2>&1; then
  echo "###STATUS(108):Downloading SteamLink (first start takes a few minutes)"
  run_flatpak install --system -y flathub "$APP"
  echo "$NOW" > "$UPDATE_STAMP"
  UPDATED=1
elif (( NOW - LAST_UPDATE >= UPDATE_DAYS * 86400 )); then
  echo "###STATUS(107):Checking for SteamLink updates"
  # Don't block a launch when offline or when Flathub is unreachable.
  if run_flatpak update --system -y "$APP"; then
    echo "$NOW" > "$UPDATE_STAMP"
    UPDATED=1
  else
    echo "Steam Link update failed, starting installed version"
  fi
else
  echo "Last checked for Steam Link updates $(( (NOW - LAST_UPDATE) / 3600 )) hours ago, not checking again yet (every $UPDATE_DAYS day(s))"
fi

# Hardware video decoding on Intel GPUs needs the runtime's VA-API extension.
# flatpak installs it by itself only when it sees the i915 kernel module; newer
# Intel GPUs use the xe driver and would decode in software. Install it for any
# Intel GPU, matching the runtime Steam Link uses now.
if grep -qsx 0x8086 /sys/class/drm/card*/device/vendor; then
  RUNTIME="$(flatpak info --system --show-runtime "$APP")"  # org.freedesktop.Platform/x86_64/25.08
  VAAPI="org.freedesktop.Platform.VAAPI.Intel/${RUNTIME#*/}"
  if ! flatpak info --system "runtime/$VAAPI" >/dev/null 2>&1; then
    echo "###STATUS(109):Downloading Intel video decoder"
    run_flatpak install --system -y flathub "runtime/$VAAPI" || echo "Could not install $VAAPI, video will be decoded in software"
  fi
  # An explicitly installed runtime is pinned, so remove the ones for older
  # runtimes here ('uninstall --unused' keeps pinned ones).
  for ref in $(flatpak list --system --runtime --columns=ref | grep '^org\.freedesktop\.Platform\.VAAPI\.Intel/' || true); do
    if [ "$ref" != "$VAAPI" ]; then
      flatpak uninstall --system --noninteractive -y "$ref" || true
      flatpak pin --system --remove "runtime/$ref" 2>/dev/null || true
    fi
  done
fi

if [ -n "$UPDATED" ]; then
  # When Steam Link moves to a newer runtime the old one (hundreds of MB) stays
  # behind; remove what nothing uses any more.
  flatpak uninstall --system --unused --noninteractive -y || echo "Could not remove unused runtimes"
fi

echo "###STATUS(110):Checking SteamLink dependencies"

# --- User -------------------------------------------------------------------
if ! id "$RUN_USER" >/dev/null 2>&1; then
  useradd --home-dir "$USER_HOME" --no-create-home --shell /bin/bash --user-group "$RUN_USER"
fi
mkdir -p "$USER_HOME"
# Steam Link keeps its settings/pairing in $USER_HOME/.var/app
[ "$(stat -c %U "$USER_HOME")" = "$RUN_USER" ] || chown -R "$RUN_USER:$RUN_USER" "$USER_HOME"

# Device nodes carry the host's group ids, which mean nothing in this image:
# add the user to a group with each one (render node, input, hidraw, sound).
for dev in /dev/dri/* /dev/input/event* /dev/hidraw* /dev/snd/*; do
  [ -e "$dev" ] || continue
  gid="$(stat -c %g "$dev")"
  [ "$gid" = "0" ] && continue
  group="$(getent group "$gid" | cut -d: -f1)"
  if [ -z "$group" ]; then
    group="host$gid"
    groupadd -g "$gid" "$group"
  fi
  id -nG "$RUN_USER" | tr ' ' '\n' | grep -qx "$group" || usermod -aG "$group" "$RUN_USER"
done

# --- Runtime environment ----------------------------------------------------
# /run is the host's (bind-mounted), so keep our sockets in a private dir.
export XDG_RUNTIME_DIR=/tmp/steamlink-runtime
rm -rf "$XDG_RUNTIME_DIR"
mkdir -p -m 0700 "$XDG_RUNTIME_DIR/pulse"
chown -R "$RUN_USER:$RUN_USER" "$XDG_RUNTIME_DIR"
# PulseAudio runs as root and insists on owning its own dirs
PULSE_DIR=/tmp/steamlink-pulse
rm -rf "$PULSE_DIR"
mkdir -p -m 0755 "$PULSE_DIR/socket"
mkdir -p -m 0700 "$PULSE_DIR/runtime"
export PULSE_SERVER="unix:$PULSE_DIR/socket/native"
ln -s "$PULSE_DIR/socket/native" "$XDG_RUNTIME_DIR/pulse/native"

if [ -n "$STEAMLINK_HEADLESS_TEST" ]; then
  export WLR_BACKENDS=headless
  export WLR_RENDERER=pixman
  export WLR_LIBINPUT_NO_DEVICES=1
else
  # Kodi still owns the display and the sound card: ask the host to stop it.
  echo "###STATUS(120):Launching SteamLink"
  echo "###ACTION(kodi-stop)"

  if [ -e /dev/fb0 ]; then
    echo "Setting splash screen"
    $HOME/bin/png2fb.py /dev/fb0 /data/splash.png > /dev/null 2>&1 &
  fi

  echo "Waiting for kodi to stop..."
  t=0
  until [ -e /data/.waitforkodi ] || (( t++ >= 300 )); do # 30 seconds
    sleep 0.1
  done
  [ -e /data/.waitforkodi ] && echo "Kodi has stopped, continuing" || echo "Timed out waiting for Kodi to stop"

  wait # Let the splash finish writing to the framebuffer before KMS takes over
fi

# --- Seat -------------------------------------------------------------------
# seatd opens DRM/input devices as root and passes them to cage. Its socket
# lives in the host's /run, LibreELEC doesn't run seatd itself.
rm -f /run/seatd.sock
seatd -g "$RUN_USER" &
SEATD_PID=$!
for i in $(seq 1 50); do
  [ -S /run/seatd.sock ] && break
  sleep 0.1
done
if [ -S /run/seatd.sock ]; then
  export LIBSEAT_BACKEND=seatd
else
  echo "seatd did not start"
fi

# --- Audio ------------------------------------------------------------------
# Kodi's setting looks like 'ALSA:hdmi:CARD=PCH,DEV=0' (steamlink.py passes
# the part after 'ALSA:'). Newer Kodi appends a display name after '|'
# ('...|HDA Intel PCH, HDMI 0'), which is not part of the ALSA name: drop it
# here too, in case an older steamlink.py passed it on. Kodi uses '@' as a
# placeholder for its own device type; plughw: opens the same card/device with
# format conversion.
AUDIO_DEVICE="$(head -n 1 /data/.kodi-audio-device 2>/dev/null || true)"
AUDIO_DEVICE="${AUDIO_DEVICE%%|*}"
AUDIO_DEVICE="${AUDIO_DEVICE/#@:/plughw:}"

PULSE_CONFIG="$PULSE_DIR/steamlink.pa"
{
  echo ".fail"
  # Runs as root, so let the Steam Link user in without a cookie
  echo "load-module module-native-protocol-unix auth-anonymous=1 socket=$PULSE_DIR/socket/native"
  echo ".nofail"
  if [ -n "$AUDIO_DEVICE" ] && [ "$AUDIO_DEVICE" != "default" ]; then
    echo "load-module module-alsa-sink device=\"$AUDIO_DEVICE\" sink_name=kodi"
    echo "set-default-sink kodi"
  else
    echo "load-module module-udev-detect"
  fi
  echo "load-module module-always-sink"
} > "$PULSE_CONFIG"

echo "Starting PulseAudio (device: ${AUDIO_DEVICE:-auto})"
# PulseAudio drops root's capabilities first, so it needs a home of its own
# that it can write to (/data may belong to another uid).
HOME="$PULSE_DIR/runtime" XDG_CONFIG_HOME="$PULSE_DIR/runtime" XDG_RUNTIME_DIR="$PULSE_DIR/runtime" \
  pulseaudio -n -F "$PULSE_CONFIG" --exit-idle-time=-1 --daemonize=no --log-target=stderr --log-level=notice &
PULSE_PID=$!

cleanup() {
  kill "$HOTKEY_PID" "$PULSE_PID" "$SEATD_PID" 2>/dev/null || true
  rm -f /run/seatd.sock
}
trap cleanup EXIT

# --- Run --------------------------------------------------------------------
# cage exits when Steam Link exits, which ends this container and lets run.sh
# start Kodi again.
USER_ENV=(HOME="$USER_HOME" USER="$RUN_USER" XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR"
  PULSE_SERVER="$PULSE_SERVER" LANG=C.UTF-8)
# Only pass what is set: an empty WLR_BACKENDS/LIBSEAT_BACKEND is an error.
for var in LIBSEAT_BACKEND WLR_BACKENDS WLR_RENDERER WLR_LIBINPUT_NO_DEVICES; do
  if [ -n "${!var}" ]; then USER_ENV+=("$var=${!var}"); fi
done
RUN=(runuser -u "$RUN_USER" -- env "${USER_ENV[@]}" \
  dbus-run-session -- cage -d -- flatpak run --system "$APP")

# The desktop Steam Link has no Exit button and cage has no window controls,
# so exit-hotkey.py watches for Ctrl+Alt+Backspace and/or a held gamepad
# combination (both set in the add-on settings) and signals this script. Exiting ends the container; run.sh restarts Kodi.
trap 'echo "Exit hotkey pressed, closing Steam Link"; exit 0' USR1
EXIT_KEYBOARD=1 EXIT_GAMEPAD=l1r1 EXIT_HOLD=1
# Written by run.sh from the add-on settings: plain KEY=value lines
if [ -f /data/.exit-hotkey ]; then
  while IFS='=' read -r key value; do
    case "$key" in
      EXIT_KEYBOARD|EXIT_GAMEPAD|EXIT_HOLD) printf -v "$key" '%s' "$value" ;;
    esac
  done < /data/.exit-hotkey
fi
echo "Exit hotkey: keyboard=$EXIT_KEYBOARD gamepad=$EXIT_GAMEPAD hold=${EXIT_HOLD}s"
python3 "$HOME/bin/exit-hotkey.py" --keyboard "$EXIT_KEYBOARD" --gamepad "$EXIT_GAMEPAD" \
  --hold "$EXIT_HOLD" "$$" &
HOTKEY_PID=$!

if [ -n "$STEAMLINK_HEADLESS_TEST" ]; then
  RUN=(timeout "$STEAMLINK_HEADLESS_TEST" "${RUN[@]}")
fi

echo "EXEC ${RUN[*]}"
# Run in the background and 'wait': bash only runs the USR1 trap between
# commands, and 'wait' can be interrupted by it where a foreground job can't.
"${RUN[@]}" &
RUN_PID=$!
status=0
wait "$RUN_PID" || status=$?

# Headless test: 124 means Steam Link was still running at the timeout.
if [ -n "$STEAMLINK_HEADLESS_TEST" ] && [ "$status" -eq 124 ]; then
  exit 0
fi
exit "$status"

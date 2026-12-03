#!/bin/bash
# Container entrypoint (Ubuntu 24.04 image, see libreelec/docker.sh).
#
# Runs one desktop app (a Flathub app or an AppImage, see prepare-app.py) full
# screen on LibreELEC, which has no display server or desktop libraries of its
# own: inside 'cage', a single-window Wayland kiosk compositor that drives the
# screen directly over DRM/KMS (with XWayland for X11 apps).
#
# Same setup as the Steamlink and VitaPlex add-ons: cage refuses to run as
# root, so the app runs as the user 'app'; seatd (root) hands it the DRM and
# input devices, PulseAudio (root) owns the sound card Kodi was using.
#
# Status lines (###STATUS / ###ACTION) are read by launcher.py and run.sh.
#
# APPLAUNCHER_HEADLESS_TEST=<seconds> is for testing only: it skips stopping
# Kodi, renders off-screen and stops the app after that many seconds.
set -e

RUN_USER=app
USER_HOME=/data/home

echo "###STATUS(104):Preparing"

export DEBIAN_FRONTEND=noninteractive
export HOME=/data

chmod +x $HOME/bin/*.sh $HOME/bin/*.py

# --- Dependencies -----------------------------------------------------------
echo "APT::Get::Assume-Yes \"true\";" > /etc/apt/apt.conf.d/90assumeyes

# Kiosk, audio, Flatpak, and the libraries AppImages commonly leave to the
# system: Mesa (GL/EGL/Vulkan/VA-API), X11/Wayland clients, and for
# Electron/Chromium-based apps GTK, NSS and friends.
deps='ca-certificates python3 cage seatd xwayland dbus dbus-user-session pulseaudio flatpak
  libgl1 libegl1 libgles2 libgl1-mesa-dri libgbm1 libdrm2 libvulkan1 mesa-vulkan-drivers mesa-va-drivers
  libx11-6 libx11-xcb1 libxcb1 libxcb-shape0 libxcb-shm0 libxcb-xfixes0 libxcb-render0 libxext6
  libxrandr2 libxi6 libxinerama1 libxcursor1 libxrender1 libxfixes3 libxss1 libxtst6 libxshmfence1
  libwayland-client0 libwayland-cursor0 libwayland-egl1 libxkbcommon0 libxkbcommon-x11-0
  libdbus-1-3 libudev1 libasound2t64 libgtk-3-0t64 libnss3 libatk-bridge2.0-0t64 libsecret-1-0
  libnotify4 libcups2t64 fonts-dejavu-core fonts-noto-color-emoji'
if [ "$(uname -m)" = "x86_64" ]; then
  deps="$deps intel-media-va-driver"   # hardware video decoding on Intel graphics
fi

missing_deps=''
for dep in $deps; do
  dpkg-query -W -f='${Status}' "$dep" 2>/dev/null | grep -q 'install ok installed' || missing_deps="$missing_deps $dep"
done

if [ -n "$missing_deps" ]; then
  echo "###STATUS(105):Installing the app environment (first start takes a few minutes)"
  apt-get update
  apt-get --no-install-recommends install $missing_deps
fi

# Flatpak apps live in the add-on's data folder, so a container reset (or a
# new image) doesn't download them all again.
mkdir -p /data/flatpak
if [ ! -L /var/lib/flatpak ]; then
  rm -rf /var/lib/flatpak
  ln -s /data/flatpak /var/lib/flatpak
fi

# --- The app ----------------------------------------------------------------
CMD_FILE=/tmp/app-command
python3 "$HOME/bin/prepare-app.py" "$CMD_FILE"
mapfile -d '' APP_CMD < "$CMD_FILE"

echo "###STATUS(110):Starting"
# AppImages leave some libraries to the system: name any that are missing.
APPDIR="$(printf '%s\n' "${APP_CMD[@]}" | sed -n 's/^APPDIR=//p')"
if [ -n "$APPDIR" ]; then
  missing_libs="$(find "$APPDIR" -type f \( -name '*.so*' -o -perm -u+x \) 2>/dev/null | head -500 | while read -r f; do
    LD_LIBRARY_PATH="$APPDIR/usr/lib:$APPDIR/usr/lib/x86_64-linux-gnu:$APPDIR/usr/lib/aarch64-linux-gnu:$APPDIR/lib" \
      ldd "$f" 2>/dev/null | awk '/not found/ {print $1}'
  done | sort -u | tr '\n' ' ')"
  [ -n "$missing_libs" ] && echo "WARNING: libraries the app needs that are missing: $missing_libs"
fi

# --- User -------------------------------------------------------------------
if ! id "$RUN_USER" >/dev/null 2>&1; then
  useradd --home-dir "$USER_HOME" --no-create-home --shell /bin/bash --user-group "$RUN_USER"
fi
mkdir -p "$USER_HOME"
# Apps keep their logins and settings in $USER_HOME (Flatpak: ~/.var/app)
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
export XDG_RUNTIME_DIR=/tmp/applauncher-runtime
rm -rf "$XDG_RUNTIME_DIR"
mkdir -p -m 0700 "$XDG_RUNTIME_DIR/pulse"
chown -R "$RUN_USER:$RUN_USER" "$XDG_RUNTIME_DIR"
PULSE_DIR=/tmp/applauncher-pulse
rm -rf "$PULSE_DIR"
mkdir -p -m 0755 "$PULSE_DIR/socket"
mkdir -p -m 0700 "$PULSE_DIR/runtime"
export PULSE_SERVER="unix:$PULSE_DIR/socket/native"
ln -s "$PULSE_DIR/socket/native" "$XDG_RUNTIME_DIR/pulse/native"

# Flatpak needs a system bus. Run a private one rather than borrowing the
# host's: --nopidfile and its own address, so it never touches the host's
# /run/dbus (bind-mounted here).
SYSBUS=/tmp/applauncher-system-bus
rm -f "$SYSBUS"
dbus-daemon --config-file=/usr/share/dbus-1/system.conf --address="unix:path=$SYSBUS" \
  --nopidfile --fork --print-pid > /tmp/applauncher-system-bus.pid
export DBUS_SYSTEM_BUS_ADDRESS="unix:path=$SYSBUS"

if [ -n "$APPLAUNCHER_HEADLESS_TEST" ]; then
  export WLR_BACKENDS=headless
  export WLR_RENDERER=pixman
  export WLR_LIBINPUT_NO_DEVICES=1
  export LIBGL_ALWAYS_SOFTWARE=1
else
  # Kodi still owns the display and the sound card: ask the host to stop it.
  echo "###STATUS(120):Launching"
  echo "###ACTION(kodi-stop)"

  echo "Waiting for kodi to stop..."
  t=0
  until [ -e /data/.waitforkodi ] || (( t++ >= 300 )); do # 30 seconds
    sleep 0.1
  done
  [ -e /data/.waitforkodi ] && echo "Kodi has stopped, continuing" || echo "Timed out waiting for Kodi to stop"
fi

# --- Seat -------------------------------------------------------------------
# seatd opens DRM/input devices as root and passes them to cage. Its socket
# lives in the host's /run; LibreELEC doesn't run seatd itself.
if [ -z "$APPLAUNCHER_HEADLESS_TEST" ]; then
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
fi

# --- Audio ------------------------------------------------------------------
# Kodi's ALSA device as launcher.py passed it ('hdmi:CARD=PCH,DEV=0'). Kodi
# uses '@' for its own device type; plughw: opens the same card/device with
# format conversion.
AUDIO_DEVICE="$(cat /data/.kodi-audio-device 2>/dev/null || true)"
AUDIO_DEVICE="${AUDIO_DEVICE/#@:/plughw:}"

PULSE_CONFIG="$PULSE_DIR/applauncher.pa"
{
  echo ".fail"
  # Runs as root, so let the app's user in without a cookie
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
HOME="$PULSE_DIR/runtime" XDG_CONFIG_HOME="$PULSE_DIR/runtime" XDG_RUNTIME_DIR="$PULSE_DIR/runtime" \
  pulseaudio -n -F "$PULSE_CONFIG" --exit-idle-time=-1 --daemonize=no --log-target=stderr --log-level=notice &
PULSE_PID=$!

cleanup() {
  kill "$HOTKEY_PID" "$PULSE_PID" "$SEATD_PID" "$(cat /tmp/applauncher-system-bus.pid 2>/dev/null)" 2>/dev/null || true
  [ -z "$APPLAUNCHER_HEADLESS_TEST" ] && rm -f /run/seatd.sock
  true
}
trap cleanup EXIT

# --- Run --------------------------------------------------------------------
# cage exits when the app exits, which ends this container and lets run.sh
# start Kodi again.
USER_ENV=(HOME="$USER_HOME" USER="$RUN_USER" XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR"
  PULSE_SERVER="$PULSE_SERVER" DBUS_SYSTEM_BUS_ADDRESS="$DBUS_SYSTEM_BUS_ADDRESS" LANG=C.UTF-8)
# Only pass what is set: an empty WLR_BACKENDS/LIBSEAT_BACKEND is an error.
for var in LIBSEAT_BACKEND WLR_BACKENDS WLR_RENDERER WLR_LIBINPUT_NO_DEVICES LIBGL_ALWAYS_SOFTWARE; do
  if [ -n "${!var}" ]; then USER_ENV+=("$var=${!var}"); fi
done
RUN=(runuser -u "$RUN_USER" -- env "${USER_ENV[@]}" \
  dbus-run-session -- cage -d -- "${APP_CMD[@]}")

# cage has no window controls, so exit-hotkey.py watches for Ctrl+Alt+Backspace
# and/or a held gamepad combination (both set in the add-on settings) and
# signals this script. Exiting ends the container; run.sh restarts Kodi.
trap 'echo "Exit hotkey pressed, closing the app"; exit 0' USR1
EXIT_KEYBOARD=1 EXIT_GAMEPAD=l1r1 EXIT_HOLD=1
if [ -f /data/.exit-hotkey ]; then
  while IFS='=' read -r key value; do
    case "$key" in
      EXIT_KEYBOARD|EXIT_GAMEPAD|EXIT_HOLD) printf -v "$key" '%s' "$value" ;;
    esac
  done < /data/.exit-hotkey
fi
if [ -z "$APPLAUNCHER_HEADLESS_TEST" ]; then
  echo "Exit hotkey: keyboard=$EXIT_KEYBOARD gamepad=$EXIT_GAMEPAD hold=${EXIT_HOLD}s"
  python3 "$HOME/bin/exit-hotkey.py" --keyboard "$EXIT_KEYBOARD" --gamepad "$EXIT_GAMEPAD" \
    --hold "$EXIT_HOLD" "$$" &
  HOTKEY_PID=$!
else
  RUN=(timeout "$APPLAUNCHER_HEADLESS_TEST" "${RUN[@]}")
fi

echo "EXEC ${RUN[*]}"
# Run in the background and 'wait': bash only runs the USR1 trap between
# commands, and 'wait' can be interrupted by it where a foreground job can't.
"${RUN[@]}" &
RUN_PID=$!
status=0
wait "$RUN_PID" || status=$?

# Headless test: 124 means the app was still running at the timeout.
if [ -n "$APPLAUNCHER_HEADLESS_TEST" ] && [ "$status" -eq 124 ]; then
  echo "Headless test: app ran for ${APPLAUNCHER_HEADLESS_TEST}s"
  exit 0
fi
exit "$status"

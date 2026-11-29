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
# Status lines (###STATUS / ###ACTION) are read by steamlink.py and run.sh, as
# on the Raspberry Pi path.
#
# STEAMLINK_HEADLESS_TEST=<seconds> is for CI only: it skips stopping Kodi,
# renders off-screen and stops Steam Link after that many seconds.
set -e

APP=com.valvesoftware.SteamLink

echo "###STATUS(104):Preparing to start SteamLink"

export DEBIAN_FRONTEND=noninteractive
export HOME=/data

chmod +x $HOME/bin/*.sh $HOME/bin/*.py

# --- Dependencies -----------------------------------------------------------
echo "APT::Get::Assume-Yes \"true\";" > /etc/apt/apt.conf.d/90assumeyes

deps='ca-certificates flatpak cage xwayland dbus pulseaudio python3-pil python3-numpy'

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
echo "###STATUS(107):Checking for SteamLink updates"
flatpak remote-add --system --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo

if ! flatpak info --system "$APP" >/dev/null 2>&1; then
  echo "###STATUS(108):Downloading SteamLink (first start takes a few minutes)"
  flatpak install --system --noninteractive -y flathub "$APP"
else
  # Don't block a launch when offline or when Flathub is unreachable.
  flatpak update --system --noninteractive -y "$APP" || echo "Steam Link update failed, starting installed version"
fi

echo "###STATUS(110):Checking SteamLink dependencies"

# --- Runtime environment ----------------------------------------------------
# /run is the host's (bind-mounted), so keep our sockets in a private dir.
export XDG_RUNTIME_DIR=/tmp/steamlink-runtime
rm -rf "$XDG_RUNTIME_DIR"
mkdir -p -m 0700 "$XDG_RUNTIME_DIR"

# Root in a privileged container: open DRM/input devices directly instead of
# going through logind/seatd, neither of which exists here.
export LIBSEAT_BACKEND=noop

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

# --- Audio ------------------------------------------------------------------
# Kodi's setting looks like 'ALSA:hdmi:CARD=PCH,DEV=0' (steamlink.py passes
# the part after 'ALSA:'). Kodi uses '@' as a placeholder for its own device
# type; plughw: opens the same card/device with format conversion.
AUDIO_DEVICE="$(cat /data/.kodi-audio-device 2>/dev/null || true)"
AUDIO_DEVICE="${AUDIO_DEVICE/#@:/plughw:}"

PULSE_CONFIG="$XDG_RUNTIME_DIR/steamlink.pa"
{
  echo ".fail"
  echo "load-module module-native-protocol-unix"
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
pulseaudio -n -F "$PULSE_CONFIG" --exit-idle-time=-1 --daemonize=no --log-target=stderr &
PULSE_PID=$!

cleanup() {
  kill "$PULSE_PID" 2>/dev/null || true
}
trap cleanup EXIT

# --- Run --------------------------------------------------------------------
# cage exits when Steam Link exits, which ends this container and lets run.sh
# start Kodi again.
RUN=(dbus-run-session -- cage -d -- flatpak run --system "$APP")

echo "EXEC ${RUN[*]}"
if [ -n "$STEAMLINK_HEADLESS_TEST" ]; then
  status=0
  timeout "$STEAMLINK_HEADLESS_TEST" "${RUN[@]}" || status=$?
  # 124: still running when the timeout hit, which is what the test wants.
  [ "$status" -eq 124 ] && exit 0 || exit "$status"
fi
"${RUN[@]}"

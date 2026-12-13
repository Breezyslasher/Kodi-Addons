#!/bin/bash

set -e

TOP=$(cd "$(dirname "$0")" && pwd)

source $TOP/common.sh

# steamlink.py waits for a ###ERROR or ###ACTION line, so any failure has to
# be reported, also the early ones that 'set -e' turns into an exit (docker
# missing or not running, the image download failing offline...).
ERROR_REPORTED=''
on_exit()
{
  local rc=$?
  if [ "$rc" != "0" ] && [ -z "$ERROR_REPORTED" ]; then
    echo "###ERROR($rc)"
  fi
}
trap on_exit EXIT

function die()
{
  echo "$@"
  echo "###ERROR(1):$*"
  ERROR_REPORTED=1
  exit 1
}

if [ -f "$TOP/$PLATFORM_ID/docker.sh" ]; then
  source "$TOP/$PLATFORM_ID/docker.sh"
else
  die "No docker environment available/support for $PLATFORM_ID"
fi

if [ -z "$DOCKER_BASE" ]; then
  die "No docker base image found for $PLATFORM_ID"
fi

command -v docker > /dev/null || die "Docker was not found. Install the Docker add-on (LibreELEC repository, Services)."
docker info > /dev/null 2>&1 || die "Docker is not running. Check the Docker add-on."

function cleanup() {
  retval=$?
  echo "TODO: Cleanup any temporary images? (ie. steamlink_base)"

  if [ ! -z "$(docker ps -aq -f name=^steamlink_base$)" ]; then
    echo "Cleaning up transient docker container..."
    docker rm steamlink_base
  fi
}

echo "###STATUS(100):Preparing to launch SteamLink"
mkdir -v -p "$ADDON_PROFILE_PATH/data/bin"
cp -v $TOP/bin/*.sh $ADDON_PROFILE_PATH/data/bin/
cp -v $TOP/bin/*.py $ADDON_PROFILE_PATH/data/bin/
chmod +x "$ADDON_PROFILE_PATH"/data/bin/*.sh "$ADDON_PROFILE_PATH"/data/bin/*.py
cp -v $TOP/../splash.png $ADDON_PROFILE_PATH/data/

echo "###STATUS(990):Migrating data"
if [ -d "$ADDON_PROFILE_PATH/steamlink-home/.local/share/Valve Corporation" ]; then
  if [ ! -d "$ADDON_PROFILE_PATH/data/Valve Corporation" ]; then
    echo "Migrating SteamLink settings"
    mv "$ADDON_PROFILE_PATH/steamlink-home/.local/share/Valve Corporation" "$ADDON_PROFILE_PATH/data/Valve Corporation"
  fi
fi

if [ -d "$ADDON_PROFILE_PATH/steamlink-home/.config/Valve Corporation" ]; then
  if [ ! -d "$ADDON_PROFILE_PATH/data/.config/Valve Corporation" ]; then
    echo "Migrating SteamLink settings (.config)"
    mkdir -v -p "$ADDON_PROFILE_PATH/data/.config"
    mv "$ADDON_PROFILE_PATH/steamlink-home/.config/Valve Corporation" "$ADDON_PROFILE_PATH/data/.config/Valve Corporation"
  fi
fi

if [ -d "$ADDON_PROFILE_PATH/steamlink" ]; then
  echo "Removing old steamlink installation"
  rm -rf "$ADDON_PROFILE_PATH/steamlink"
fi

# The entrypoint inside the container: the Raspberry Pi image runs Valve's
# apt package, x86_64 runs the Flathub build (see libreelec/docker.sh).
DOCKER_LAUNCH="${DOCKER_LAUNCH:-launch.sh}"

# Tell the container which audio device Kodi uses, so Steam Link plays on the
# same output (x86_64 only; the Raspberry Pi path ignores it).
echo "${KODI_AUDIO_DEVICE:-}" > "$ADDON_PROFILE_PATH/data/.kodi-audio-device"

# Exit hotkey settings for the container (x86_64; see bin/exit-hotkey.py)
{
  echo "EXIT_KEYBOARD=${STEAMLINK_EXIT_KEYBOARD:-1}"
  echo "EXIT_GAMEPAD=${STEAMLINK_EXIT_GAMEPAD:-l1r1}"
  echo "EXIT_HOLD=${STEAMLINK_EXIT_HOLD:-1}"
} > "$ADDON_PROFILE_PATH/data/.exit-hotkey"

# How often (days, 0 = every launch) to check for Steam Link updates (x86_64)
echo "${STEAMLINK_UPDATE_DAYS:-1}" > "$ADDON_PROFILE_PATH/data/.update-check"

if [ -n "$PLATFORM_HINT" ]; then
  echo "Warning: $PLATFORM_HINT"
fi

# A container created by an earlier version may use a different image (before
# x86_64 support it always got the ARM Raspberry Pi OS image, which can never
# run on x86_64) or entrypoint. Re-create it so it matches this platform.
if [ -n "$(docker ps -a -q -f name=^steamlink$ 2> /dev/null)" ]; then
  CURRENT_IMAGE="$(docker inspect -f '{{.Config.Image}}' steamlink 2> /dev/null || true)"
  CURRENT_CMD="$(docker inspect -f '{{join .Config.Cmd " "}}' steamlink 2> /dev/null || true)"
  if [ "$CURRENT_IMAGE" != "$DOCKER_BASE" ] || [ "$CURRENT_CMD" != "/data/bin/$DOCKER_LAUNCH" ]; then
    echo "Existing container uses '$CURRENT_IMAGE' ($CURRENT_CMD), expected '$DOCKER_BASE' (/data/bin/$DOCKER_LAUNCH); re-creating it"
    docker rm -f steamlink
  fi
fi

if [ -z "$(docker ps -a -q -f name=^steamlink$ 2> /dev/null)" ]; then
  echo "###STATUS(102):Creating SteamLink container"
  docker create \
    --privileged \
    --tty \
    --volume /run:/run \
    --volume /dev/input:/dev/input \
    --volume /dev/usb:/dev/usb \
    --network="host" \
    --volume "$ADDON_PROFILE_PATH/data:/data" \
    --name steamlink \
    --entrypoint /bin/bash \
    "$DOCKER_BASE" \
    "/data/bin/$DOCKER_LAUNCH" \
    || die "Could not create the SteamLink container. The first start downloads it, so check the internet connection."
fi

if [ -f "$TOP/$PLATFORM_ID/kodi-start.sh" ]; then
  . "$TOP/$PLATFORM_ID/kodi-start.sh"
fi

stop_container()
{
  # 'systemctl stop' signals every process of the unit, so 'tee' (launch.sh)
  # may already be gone: writing anything first would kill this script with
  # SIGPIPE before the container is stopped. Stop it first, quietly.
  ERROR_REPORTED=1
  docker stop steamlink > /dev/null 2>&1 || true
  echo "Stopped container"
}

stop_kodi()
{
  if [ -f "$TOP/$PLATFORM_ID/kodi-stop.sh" ]; then
    . "$TOP/$PLATFORM_ID/kodi-stop.sh"
  fi

  echo "Signalling Kodi has stopped"
  touch "$ADDON_PROFILE_PATH/data/.waitforkodi"
}

rm -f "$ADDON_PROFILE_PATH/data/.waitforkodi"

KODI_STOPPED=0
parse_result() {
  while read -r line; do
    echo "$line"

    if [[ "$line" = '###ACTION(kodi-stop)'* ]]; then
      KODI_STOPPED=1
      stop_kodi &
    fi
  done
}

# Cancelling the launch in Kodi runs 'systemctl stop steamlink', which sends
# SIGTERM: stop the container as well, or it carries on in the background.
trap 'stop_container; exit 143' TERM
trap 'stop_container; exit 130' INT

echo "###STATUS(103):Starting SteamLink container"
parse_result < <(docker start --attach --interactive steamlink)

# A container that failed before Steam Link started (no network for the first
# download, a failed install...) used to look like success: the Kodi dialog
# just closed. Report it so steamlink.py shows an error. Once Kodi has been
# stopped, Steam Link ran and its exit code is not a launch failure.
EXIT_CODE="$(docker inspect -f '{{.State.ExitCode}}' steamlink 2> /dev/null || echo 1)"
if [ "$KODI_STOPPED" = "0" ] && [ "$EXIT_CODE" != "0" ]; then
  echo "SteamLink container exited with $EXIT_CODE before SteamLink started"
  echo "###ERROR($EXIT_CODE):${PLATFORM_HINT:-}"
  ERROR_REPORTED=1
  exit 1
fi

echo "###ACTION(kodi-start)"

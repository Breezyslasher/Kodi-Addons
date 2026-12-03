#!/bin/bash

set -e

TOP=$(cd "$(dirname "$0")" && pwd)

source $TOP/common.sh

function die()
{
  echo "$@"
  echo "###ERROR(1)"
  exit 1
}

if [ -f "$TOP/$PLATFORM_ID/docker.sh" ]; then
  source "$TOP/$PLATFORM_ID/docker.sh"
else
  die "No docker environment available/support for $PLATFORM_ID"
fi

if [ -z "$DOCKER_BASE" ]; then
  die "App Launcher does not support $ARCH"
fi

command -v docker >/dev/null 2>&1 || die "Docker not found: install it from the LibreELEC add-on repository (Services > Docker) and reboot"

echo "###STATUS(100):Preparing"
mkdir -v -p "$ADDON_PROFILE_PATH/data/bin"
cp -v $TOP/bin/*.sh $TOP/bin/*.py "$ADDON_PROFILE_PATH/data/bin/"

[ -f "$ADDON_PROFILE_PATH/data/launch.json" ] || die "No app chosen (launch.json missing)"

# Kodi's audio device, so the app plays on the same output
echo "${KODI_AUDIO_DEVICE:-}" > "$ADDON_PROFILE_PATH/data/.kodi-audio-device"

# Exit hotkey settings for the container (see bin/exit-hotkey.py)
{
  echo "EXIT_KEYBOARD=${APPLAUNCHER_EXIT_KEYBOARD:-1}"
  echo "EXIT_GAMEPAD=${APPLAUNCHER_EXIT_GAMEPAD:-l1r1}"
  echo "EXIT_HOLD=${APPLAUNCHER_EXIT_HOLD:-1}"
} > "$ADDON_PROFILE_PATH/data/.exit-hotkey"

# Re-create a container made for another image or entrypoint (an older
# add-on version). The label records them.
CONFIG="$DOCKER_BASE /data/bin/$DOCKER_LAUNCH"
if [ -n "$(docker ps -a -q -f name=^applauncher$ 2> /dev/null)" ]; then
  CURRENT="$(docker inspect -f '{{index .Config.Labels "applauncher.config"}}' applauncher 2> /dev/null || true)"
  if [ "$CURRENT" != "$CONFIG" ]; then
    echo "Existing container is '$CURRENT', expected '$CONFIG'; re-creating it"
    docker rm -f applauncher
  fi
fi

if [ -z "$(docker ps -a -q -f name=^applauncher$ 2> /dev/null)" ]; then
  echo "###STATUS(102):Creating the app container (first start only)"
  docker create \
    --privileged \
    --tty \
    --volume /run:/run \
    --volume /dev/input:/dev/input \
    --volume /dev/usb:/dev/usb \
    --network="host" \
    --shm-size=1g \
    --volume "$ADDON_PROFILE_PATH/data:/data" \
    --label "applauncher.config=$CONFIG" \
    ${APPLAUNCHER_HEADLESS_TEST:+--env APPLAUNCHER_HEADLESS_TEST=$APPLAUNCHER_HEADLESS_TEST} \
    --name applauncher \
    --entrypoint /bin/bash \
    "$DOCKER_BASE" \
    "/data/bin/$DOCKER_LAUNCH"
fi

if [ -f "$TOP/$PLATFORM_ID/kodi-start.sh" ]; then
  . "$TOP/$PLATFORM_ID/kodi-start.sh"
fi

stop_container()
{
  echo "Stopping container"
  docker stop applauncher
}

on_error()
{
  LASTERROR=$?
  echo "###ERROR($LASTERROR)"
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

parse_result() {
  while read line; do
    echo "$line"

    if [[ "$line" = '###ACTION(kodi-stop)'* ]]; then
      stop_kodi &
    fi
  done
}

trap on_error ERR
trap stop_container SIGINT

echo "###STATUS(103):Starting the app container"
parse_result < <(docker start --attach --interactive applauncher)

STATUS="$(docker inspect -f '{{.State.ExitCode}}' applauncher 2>/dev/null || echo 0)"
if [ "$STATUS" != "0" ] && [ ! -e "$ADDON_PROFILE_PATH/data/.waitforkodi" ]; then
  # Failed before Kodi was stopped (no network on first start, ...)
  echo "###ERROR($STATUS)"
fi

echo "###ACTION(kodi-start)"

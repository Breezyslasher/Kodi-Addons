#!/bin/bash

# ARCH comes from get-platform.sh (aarch64 is reported as arm64).
case "$ARCH" in
  x86_64)
    # Valve ships Steam Link for x86_64 Linux only on Flathub; the 'steamlink'
    # apt package exists only in the Raspberry Pi OS repository (armhf/arm64).
    DOCKER_BASE="debian:bookworm"
    DOCKER_LAUNCH="launch-x86_64.sh"
    ;;
  *)
    DOCKER_BASE="dtcooper/raspberrypi-os:bookworm"
    DOCKER_LAUNCH="launch.sh"
    # Valve publishes Steam Link for ARM only as the Raspberry Pi package (the
    # Flathub build is x86_64 only), so other ARM boxes (Amlogic, Rockchip,
    # Allwinner...) are not expected to work. Say so if the launch fails.
    MODEL="$(tr -d '\0' 2> /dev/null < /proc/device-tree/model || true)"
    if [[ "$MODEL" != *"Raspberry Pi"* ]]; then
      PLATFORM_HINT="Valve makes Steam Link for ARM only for the Raspberry Pi, and this device is ${MODEL:-not one}. It is unlikely to work here."
    fi
    ;;
esac

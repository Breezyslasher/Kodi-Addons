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
    ;;
esac

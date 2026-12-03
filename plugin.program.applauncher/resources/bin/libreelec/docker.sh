#!/bin/bash

# Ubuntu 24.04: AppImages are mostly built on Ubuntu, and a recent glibc
# runs the widest range of them. Flatpak works on any base.
# ARCH comes from get-platform.sh (aarch64 is reported as arm64).
case "$ARCH" in
  x86_64|arm64)
    DOCKER_BASE="ubuntu:24.04"
    DOCKER_LAUNCH="launch-container.sh"
    ;;
esac

#!/bin/bash
# Reset: remove the SteamLink container. The next launch creates it again
# (and on x86_64 downloads Steam Link again). Settings and pairing are kept in
# the add-on data folder.

TOP=$(cd "$(dirname "$0")" && pwd)

# Puts docker on the PATH (on LibreELEC it lives in the Docker add-on)
source "$TOP/common.sh"

if [ -n "$(docker ps -a -q -f name=^steamlink$)" ]; then
  docker rm -f steamlink
  echo "SteamLink container removed"
else
  echo "No SteamLink container to remove"
fi

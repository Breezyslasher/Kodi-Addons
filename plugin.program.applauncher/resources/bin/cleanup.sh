#!/bin/bash
# Remove the container: the next launch re-creates it and reinstalls its
# packages. The apps, their logins and settings (addon_data/.../data) stay.

TOP=$(cd "$(dirname "$0")" && pwd)
source "$TOP/common.sh"

docker stop applauncher 2>/dev/null
docker rm applauncher 2>/dev/null
true

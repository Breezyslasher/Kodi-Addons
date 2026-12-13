#!/bin/bash

TOP=$(cd "$(dirname "$0")" && pwd)

source $TOP/common.sh

# pipefail: the unit fails when run.sh does, not only when tee does
set -o pipefail
bash $TOP/run.sh 2>&1 | tee "$ADDON_PROFILE_PATH/steamlink.log"

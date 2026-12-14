#!/usr/bin/env bash
# Start CamoFox on loopback only, with profiles/cookies/traces kept apart
# from your normal browser. REST API: http://127.0.0.1:9377
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
tool_dir="${CAMOFOX_DIR:-$script_dir/camofox-browser}"
state_dir="${CAMOFOX_STATE_DIR:-$script_dir/../../artifacts/camofox}"

if [[ ! -f "$tool_dir/server.js" ]]; then
  echo "CamoFox is not installed in $tool_dir. Run $script_dir/setup.sh first." >&2
  exit 1
fi

mkdir -p "$state_dir"/{cache,cookies,profiles,traces}

export XDG_CACHE_HOME="$state_dir/cache"
export CAMOFOX_BIND_HOST="127.0.0.1"
export CAMOFOX_CRASH_REPORT_ENABLED="false"
export CAMOFOX_DISABLE_DEFAULT_ADDONS="true"
export CAMOFOX_COOKIES_DIR="$state_dir/cookies"
export CAMOFOX_PROFILE_DIR="$state_dir/profiles"
export CAMOFOX_TRACES_DIR="$state_dir/traces"
export MAX_SESSIONS="${MAX_SESSIONS:-4}"
export MAX_TABS_PER_SESSION="${MAX_TABS_PER_SESSION:-6}"
export MAX_TABS_GLOBAL="${MAX_TABS_GLOBAL:-12}"

cd -- "$tool_dir"
exec node server.js

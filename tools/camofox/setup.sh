#!/usr/bin/env bash
# Install CamoFox (jo-inc/camofox-browser, MIT) at a pinned commit and apply
# the local patch: camoufox-js 0.12.0 + GeoIP-consistent locale/timezone
# without a proxy (upstream hard-codes San Francisco when no proxy is set).
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
target="${CAMOFOX_DIR:-$script_dir/camofox-browser}"
repo="https://github.com/jo-inc/camofox-browser.git"
commit="8b5b0959adfadadae38ecce9d7eed706ab102bf1"  # v1.13.0, 2026-07-20

if [[ ! -d "$target/.git" ]]; then
  git clone "$repo" "$target"
fi
cd -- "$target"
git fetch --quiet origin
git checkout --quiet "$commit"
if git apply --check "$script_dir/geoip-and-camoufox-0.12.patch" 2>/dev/null; then
  git apply "$script_dir/geoip-and-camoufox-0.12.patch"
  echo "Patch applied."
else
  echo "Patch already applied or not applicable; leaving the tree as is."
fi
npm install
npx camoufox-js fetch
echo "CamoFox installed in $target. Start it with: $script_dir/run.sh"

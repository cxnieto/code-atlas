#!/usr/bin/env bash
# Clone the measured repos at the commits in repos.txt and install them, so run_evals.py can trace their tests.
set -euo pipefail
dest=${1:-repos}
mkdir -p "$dest"
while read -r name commit; do
  [ -d "$dest/$name" ] || git clone -q "https://github.com/cxnieto/$name" "$dest/$name"
  git -C "$dest/$name" checkout -q "$commit"
  pip install -q -e "$dest/$name[dev]" || pip install -q -e "$dest/$name"
done < "$(dirname "$0")/repos.txt"

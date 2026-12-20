#!/usr/bin/env bash
set -euo pipefail
umask 022
cd "$(dirname "$0")"
root=$PWD
[[ $EUID != 0 && $(uname -sm) == 'Linux x86_64' && $root != *[[:space:]]* ]] || {
  echo 'Use a non-root Linux x86_64 account in a path without whitespace.' >&2; exit 1;
}
export LANG=C.UTF-8 LC_ALL=C.UTF-8 GIT_TERMINAL_PROMPT=0 GIT_CEILING_DIRECTORIES=$root
export HOME=$root/home
jobs=${JOBS:-4}
[[ $jobs =~ ^[1-9][0-9]*$ ]] || exit 2
export GOMAXPROCS=$jobs
mkdir -p home logs
exec 9>logs/build.lock
flock -n 9 || { echo 'Workspace is in use' >&2; exit 1; }

extract() {
  local src
  src=$(awk -v prefix="archives/$1-" 'index($2,prefix)==1 {print $2}' SOURCES.sha256)
  [[ -f $src ]]
  mkdir "$2"
  tar -xzf "$src" --strip-components=1 -C "$2"
}

prepare() {
  for path in lede feed-src output; do
    [[ ! -e $path && ! -L $path ]] || { echo "Use a fresh checkout: $path exists" >&2; exit 1; }
  done
  bash scripts/fetch.sh fetch
  extract coolsnowwolf__lede lede
  mkdir feed-src
  : > lede/feeds.conf
  for feed in packages luci routing helloworld; do
    owner=coolsnowwolf
    if [[ $feed == helloworld ]]; then owner=fw876; fi
    extract "${owner}__${feed}" "feed-src/$feed"
    printf 'src-link %s %s/feed-src/%s\n' "$feed" "$root" "$feed" >> lede/feeds.conf
  done
  mkdir -p lede/dl
  cp --reflink=auto archives/linux-6.18.66.tar.xz lede/dl/
  # The upstream mirror hash is for zstd. Pin the recipe, not just the filename.
  python3 - <<'PY'
import hashlib
from pathlib import Path
p = Path('lede/toolchain/fortify-headers/Makefile')
marker = b'PKG_SOURCE_DATE:=2019-04-14\n'
data = p.read_bytes().replace(marker, b'PKG_SOURCE:=$(PKG_NAME)-$(PKG_VERSION).tar.zst\n' + marker)
if hashlib.sha256(data).hexdigest() != 'f1e58413f3fe2d3ffee6978a3d76b1aefaf39a8da77ca928ff2c8bc5bca31a04':
    raise SystemExit('Unexpected fortify-headers recipe')
p.write_bytes(data)
PY
  (
    cd lede
    ./scripts/feeds update -a >../logs/feeds.log 2>&1
    ./scripts/feeds install -a >>../logs/feeds.log 2>&1
    cp ../x86.config .config
    make defconfig </dev/null >../logs/config.log 2>&1
    python3 ../scripts/verify.py config
    touch ../logs/prepared
  )
}

compile() {
  [[ -f logs/prepared && ! -e output ]] || { echo 'Prepare first; never overwrite output.' >&2; exit 1; }
  (
    cd lede
    python3 ../scripts/verify.py config
    make -j"$jobs" download </dev/null 2>&1 | tee ../logs/download.log
    (cd dl && sha256sum -c ../../ADGUARD.sha256)
    make -j"$jobs" world </dev/null 2>&1 | tee ../logs/world.log
  )
}

case ${1:-all} in
  prepare) prepare ;;
  compile) compile ;;
  verify) python3 scripts/verify.py images ;;
  all) prepare; compile; python3 scripts/verify.py images ;;
  *) echo 'Usage: bash build.sh [prepare|compile|verify|all]' >&2; exit 2 ;;
esac

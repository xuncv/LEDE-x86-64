#!/usr/bin/env bash
# Adapted from xuncv/TB-RK3399ProD-LEDE scripts/fetch.sh (GPL-2.0-or-later).
# Resolve a fixed, checksummed snapshot. Do not silently accept regenerated tarballs.
set -euo pipefail
cd "$(dirname "$0")/.."
mode=${1:-fetch}
case $mode in fetch|list|check) ;; *) echo 'Usage: bash scripts/fetch.sh [fetch|list|check]' >&2; exit 2 ;; esac
if [[ $mode == fetch ]]; then
  mkdir -p archives
  tmp=$(mktemp -d archives/.fetch.XXXXXXXX)
  trap 'rm -rf -- "$tmp"' EXIT
fi
n=0
while read -r sha file; do
  [[ $sha =~ ^[a-f0-9]{64}$ ]]
  if [[ $file =~ ^archives/([a-z0-9]+)__([a-z0-9]+)-([0-9a-f]{40})\.tar\.gz$ ]]; then
    url="https://codeload.github.com/${BASH_REMATCH[1]}/${BASH_REMATCH[2]}/tar.gz/${BASH_REMATCH[3]}"
  elif [[ $file =~ ^archives/linux-6\.18\.[0-9]+\.tar\.xz$ ]]; then
    # The mirror changes only the transport; SOURCES.sha256 remains authoritative.
    kernel_base=${KERNEL_BASE:-https://cdn.kernel.org/pub/linux/kernel}
    [[ $kernel_base =~ ^https://[[:alnum:].-]+(/[[:alnum:]_./-]*)?$ ]] || {
      echo 'KERNEL_BASE must be an HTTPS mirror root (without credentials or query string).' >&2
      exit 2
    }
    url="${kernel_base%/}/v6.x/${file##*/}"
  else
    echo "Unexpected source: $file" >&2; exit 1
  fi
  ((++n))
  if [[ $mode == list ]]; then printf '%s  %s\n' "$file" "$url"; continue; fi
  if [[ $mode == fetch && ! -e $file && ! -L $file ]]; then
    echo "Fetching $file"
    curl -fsSL --retry 3 --connect-timeout 20 --speed-time 120 --speed-limit 1024 \
      --proto '=https' --proto-redir '=https' "$url" -o "$tmp/archive"
    sha256sum -c <<<"$sha  $tmp/archive"
    mv -nT "$tmp/archive" "$file"
  fi
  [[ -f $file && ! -L $file ]] || { echo "Missing regular file: $file" >&2; exit 1; }
  sha256sum -c <<<"$sha  $file"
done < SOURCES.sha256
[[ $n == 6 ]]

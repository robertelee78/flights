#!/usr/bin/env bash
set -euo pipefail

main() {
  local source='' arg previous=''
  stage=''
  for arg in "$@"; do
    if [[ $previous == --source ]]; then source=$arg; fi
    case "$arg" in
      --source=*) source=${arg#*=} ;;
      --help|-h) echo 'install.sh [--source PATH] [--presets all|none|agents,codex,claude,opencode] [--target-dir PATH] [--copy] [--replace] [--bin-dir PATH] [--no-cli] [--no-guidance]'; return ;;
    esac
    previous=$arg
  done
  command -v python3 >/dev/null && command -v git >/dev/null || { echo 'Install Python 3 and Git first.' >&2; return 1; }
  if [[ -z $source ]]; then
    local dest=${FLIGHTS_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/flights}
    if [[ -f $dest/.git/flights-install.json && ! -L $dest ]]; then
      source=$dest
    else
      [[ ! -e $dest && ! -L $dest ]] || { echo 'Install location is not a managed flights checkout.' >&2; return 2; }
      mkdir -p "$(dirname "$dest")"
      stage=$(mktemp -d "$(dirname "$dest")/.flights.XXXXXXXX")
      trap 'rm -rf -- "$stage"' EXIT
      git clone --quiet --branch main --single-branch https://github.com/robertelee78/flights.git "$stage/repo"
      source=$stage/repo
    fi
  fi
  /bin/sh "$source/bin/flights" _install "$@"
  if [[ -n $stage ]]; then rmdir "$stage"; trap - EXIT; fi
}
main "$@"

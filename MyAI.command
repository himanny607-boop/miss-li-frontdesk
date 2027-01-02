#!/bin/sh
set -eu
cd "$(dirname "$0")"
for interpreter in /opt/homebrew/bin/python3 /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3 python3; do
  if command -v "$interpreter" >/dev/null 2>&1 && "$interpreter" -IB -c 'import sys,sqlite3;sys.exit(0 if sys.version_info >= (3,11) else 1)' >/dev/null 2>&1; then
    rc=0
    "$interpreter" -IB start.py --my-ai || rc=$?
    printf '%s\n' '按回车退出。'
    read -r answer || :
    exit "$rc"
  fi
done
printf '%s\n' '本机需要 Python 3.11 或更高版本。请从 python.org 获取，装好后再双击。'
read -r answer
exit 1

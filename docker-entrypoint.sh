#!/bin/bash
set -e

if [ "$1" = migrate ]; then
  aerich upgrade
  exec python migrate.py
fi

exec python main.py "$@"  # exec: SIGTERM должен получить python, а не bash

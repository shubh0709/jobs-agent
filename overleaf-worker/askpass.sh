#!/bin/sh
case "$1" in
  *Username*) printf '%s\n' git ;;
  *Password*) printf '%s\n' "$OVERLEAF_GIT_TOKEN" ;;
esac

#!/usr/bin/env bash
# Build the release zips from the last commit into dist/.
# Each opens into a plain "homelab-command-center" folder (the version is in the file name).
set -euo pipefail
V="$1"; N=homelab-command-center
COMMON=(command_center README.md CHANGELOG.md SECURITY.md LICENSE brand/logo-horizontal.svg brand/logo-horizontal-dark.svg assets)
mkdir -p dist
git archive --format=zip --prefix="$N/" -o "dist/$N-v$V.zip" HEAD
git archive --format=zip --prefix="$N/" -o "dist/$N-docker-v$V.zip" HEAD \
  "${COMMON[@]}" Dockerfile docker-entrypoint.sh compose.yaml compose.build.yaml compose.agent.yaml .env.example .dockerignore
git archive --format=zip --prefix="$N/" -o "dist/$N-windows-v$V.zip" HEAD "${COMMON[@]}" windows
ls -l dist

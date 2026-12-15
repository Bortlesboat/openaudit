#!/usr/bin/env bash
# Builds the item files for Qwen3-8B in .data/: ./prepare.sh [blog,period,claims,...]
# `claims` downloads about 6 GB and takes some minutes. The rest is small.
set -euo pipefail
cd "$(dirname "$0")"
exec .neuronpedia/apps/nla/.venv/bin/python -m prepare.qwen3_8b "$@"

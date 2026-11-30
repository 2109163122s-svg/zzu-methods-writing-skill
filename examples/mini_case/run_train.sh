#!/usr/bin/env bash
set -euo pipefail
python3 train.py --config config.yaml --batch-size 64 --lr 3e-4 --seed 42

#!/bin/bash
# Starts PiChord. Add --gpio once the physical buttons are wired, e.g.  ./start_pichord.sh --gpio
cd "$(dirname "$0")"
source ~/pichord-env/bin/activate
python3 main.py --fullscreen "$@"

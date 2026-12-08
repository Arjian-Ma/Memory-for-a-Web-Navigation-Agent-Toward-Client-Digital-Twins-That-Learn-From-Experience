#!/bin/bash
cd "$(dirname "$0")/.." && scripts/run_experiment_a.sh screen
echo; read -n 1 -s -r -p "Done. Press any key to close."

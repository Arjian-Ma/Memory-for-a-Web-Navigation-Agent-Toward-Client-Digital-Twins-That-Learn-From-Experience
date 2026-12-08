#!/bin/bash
# Double-click in Finder: build the Amazon site map (harvest recorded runs, explore 200 pages, summarise).
exec "$(dirname "$0")/build_site_map.sh"

#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"
unset PYTHONHOME PYTHONPATH PYTHONUSERBASE PYTHONSTARTUP VIRTUAL_ENV OSMO_VIDEO_DUMP
export PYTHONNOUSERSITE=1
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/miniconda3/bin:$HOME/anaconda3/bin:/opt/miniconda3/bin"
for py in .venv/bin/python python3.13 python3.12 python3.14 python3.11 python3.10 python3; do
    if "$py" -I -c 'import sys; sys.exit(not ((3, 10) <= sys.version_info[:2] <= (3, 14)))' 2>/dev/null; then
        exec "$py" -I -u start.py "$@"
    fi
done
echo '请安装 Python 3.13 并重试。下载地址 https://www.python.org/downloads/'
exit 1

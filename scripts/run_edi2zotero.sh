#!/usr/bin/env bash
# Scheduled live run of edi2zotero (EDI data packages -> Zotero Dataset items).
# Writes logs/edi2zotero_YYYY-MM-DD.log and a matching audit workbook, and
# deletes both after 26 weeks. Exit code is edi2zotero's (non-zero on errors).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BIN="$REPO/venv/bin/edi2zotero"
LOG_DIR="$REPO/logs"
STAMP="$(date +%F)"

if [[ ! -x "$BIN" ]]; then
    echo "edi2zotero not found at $BIN -- run: venv/bin/pip install -e '.[zotero]'" >&2
    exit 2
fi
mkdir -p "$LOG_DIR"
cd "$REPO"

status=0
"$BIN" --config "$REPO/db_config.ini" --live \
    --audit-path "$LOG_DIR/edi_zotero_audit_$STAMP.xlsx" \
    >> "$LOG_DIR/edi2zotero_$STAMP.log" 2>&1 || status=$?

find "$LOG_DIR" -name 'edi2zotero_*.log' -mtime +182 -delete
find "$LOG_DIR" -name 'edi_zotero_audit_*.xlsx' -mtime +182 -delete
exit "$status"

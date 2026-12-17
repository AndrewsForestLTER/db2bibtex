"""Command-line interface for edi2zotero.

Harvests the site's EDI data package DOIs from DataCite and keeps one Zotero
"Dataset" item per package on its newest revision. Dry-run by default --
see edi_zotero.py.
"""

from __future__ import annotations

import argparse
import logging
import sys

from db2bibtex.edi_zotero import (
    DEFAULT_AUDIT_PATH,
    DEFAULT_SCOPE,
    Config,
    ZoteroDepsMissingError,
    load_config,
    run,
)


def build_parser() -> argparse.ArgumentParser:
    """Build the argparse parser for the edi2zotero CLI."""
    parser = argparse.ArgumentParser(
        description=(
            "Harvest EDI data package citations (via DataCite) into Zotero as "
            "Dataset items, one per package on its newest revision. EDI wins for "
            "the fields it owns. Never deletes. Dry-run by default; pass --live to write."
        )
    )
    parser.add_argument("--config", help="db_config.ini with a [Zotero] section and optional [EDI] section")
    parser.add_argument("--library-id", help="Zotero library ID (overrides config)")
    parser.add_argument("--library-type", choices=["user", "group"], help="Zotero library type (overrides config)")
    parser.add_argument("--api-key", help="Zotero API key (overrides config)")
    parser.add_argument("--scope", help=f"EDI scope to harvest (default: [EDI] scope or {DEFAULT_SCOPE})")
    parser.add_argument(
        "--collection-name",
        help="Also keep every EDI Dataset in this top-level collection, created if missing "
        "(default: [EDI] collection_name; if unset, items go into the main library only)",
    )
    parser.add_argument(
        "--collection",
        help="Same, but by existing collection key (default: [EDI] collection_key; overrides a name)",
    )
    parser.add_argument("--limit", type=int, help="Write at most this many items -- for a cautious first live run")
    parser.add_argument("--live", action="store_true", help="Actually write to Zotero (default: dry run)")
    parser.add_argument("--audit-path", default=DEFAULT_AUDIT_PATH, help=f"Audit workbook path (default {DEFAULT_AUDIT_PATH})")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging")
    return parser


def main(argv: "list | None" = None) -> int:
    """CLI entry point. Returns a process exit code."""
    args = build_parser().parse_args(argv)
    print(
        "note: edi2zotero has moved to https://github.com/AndrewsForestLTER/edi2zotero "
        "and will be removed from db2bibtex in v1.5.0.",
        file=sys.stderr,
    )
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    if not args.verbose:
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("urllib3").setLevel(logging.WARNING)

    try:
        file_cfg = load_config(args.config) if args.config else {}
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    library_id = args.library_id or file_cfg.get("library_id")
    library_type = args.library_type or file_cfg.get("library_type")
    api_key = args.api_key or file_cfg.get("api_key")
    missing = [
        flag
        for flag, value in [("--library-id", library_id), ("--library-type", library_type), ("--api-key", api_key)]
        if not value
    ]
    if missing:
        print(
            f"Missing required settings: {', '.join(missing)} (pass directly, or use a --config file "
            "-- see db_config.ini.example).",
            file=sys.stderr,
        )
        return 2

    cfg = Config(
        library_id=library_id,
        library_type=library_type,
        api_key=api_key,
        scope=args.scope or file_cfg.get("scope") or DEFAULT_SCOPE,
        dry_run=not args.live,
        audit_path=args.audit_path,
        # A name given on the command line beats a key from the config file.
        collection_key=args.collection or (None if args.collection_name else file_cfg.get("collection_key")),
        collection_name=args.collection_name or file_cfg.get("collection_name"),
        limit=args.limit,
    )

    try:
        plan = run(cfg, progress_callback=print)
    except ZoteroDepsMissingError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    except Exception as exc:  # noqa: BLE001 -- surfaced to the user, not swallowed
        print(f"error: edi2zotero failed: {exc}", file=sys.stderr)
        return 1

    return 1 if plan.counts().get("error") else 0


if __name__ == "__main__":
    sys.exit(main())

"""
edi_zotero.py

Harvests a site's data package citations from the Environmental Data
Initiative (EDI) and keeps them in the Zotero library as "Dataset" items,
one per package, always on the package's newest revision.

Where the citations come from: EDI's own PASTA API refuses anonymous calls
(403, even for public packages), so the package list comes from DataCite,
where EDI registers every revision's DOI under prefix 10.6073. Each DataCite
record carries the package ID in its identifier and landing-page URL
(``knb-lter-and/12197/3``, ``packageid=knb-lter-and.12197.3``), the full
author list, title, year, publisher and abstract. Every EDI revision gets
its own DOI, so records are grouped by package and only the highest
revision is kept.

How Zotero items are tracked: each item gets an ``edi:<scope>.<id>`` tag
(e.g. ``edi:knb-lter-and.12197``) -- the package without its revision, so a
new revision updates the same item (DOI, version, year, URL) instead of
adding a second one.

What one run does, per package:

- ``create``     -- no Zotero item yet: a Dataset item is created with the
                    tag.
- ``update``     -- the tagged item differs from EDI: EDI wins for the
                    fields it owns (see EDI-owned fields below); an item that
                    isn't a Dataset yet is converted to one.
- ``adopt``      -- an untagged item already carries the DOI of one of the
                    package's revisions (or its EDI landing-page URL): it is
                    converted to a Dataset, updated from EDI and tagged,
                    instead of creating a second copy.
- ``unchanged``  -- the tagged item already matches EDI.
- ``ltermeta-conflict`` -- the matching untagged item is linked to an
                    LTERMETA publication (it has a "Source DB" note), so
                    db2bibtex-sync owns it. Reported and left alone: fix the
                    record in LTERMETA, or the two tools would keep
                    overwriting each other.
- ``duplicate``  -- several Zotero items carry the same tag, or several
                    untagged items match: reported, merge them in Zotero.
- ``not-on-edi`` -- a tagged item whose package is no longer in DataCite:
                    reported, never deleted.

EDI-owned fields: title, creators, date, DOI, url, identifier (package ID
with revision), versionNumber (revision), repository (publisher), type,
abstract, language and rights. A field is only written when EDI has a value
for it, so an empty DataCite field never blanks something filled in by hand.
Tags, collections, notes and attachments people add are kept.

EDI collection: when ``collection_name`` (or ``collection_key``) is set,
every package's item is kept in that collection -- new, updated, adopted and
unchanged items alike -- so the collection holds exactly the EDI Datasets.
A named collection that doesn't exist yet is created (top level) on the
first live run. Items are only ever added to it; other collection
memberships are left alone.

Nothing is written unless ``dry_run`` is False. Writes reuse
db2bibtex.zotero_sync's batched create_items() wrapper, and every update
carries the version seen during the scan, so an item edited elsewhere in the
meantime fails with a version conflict instead of being overwritten.
"""

from __future__ import annotations

import configparser
import copy
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

try:
    import requests
except ImportError:  # pragma: no cover -- exercised via ZoteroDepsMissingError
    requests = None

from db2bibtex import zotero_sync as zsync
from db2bibtex.zotero_sync import ZoteroDepsMissingError

log = logging.getLogger(__name__)

DATACITE_API = "https://api.datacite.org/dois"
EDI_DOI_PREFIX = "10.6073"
DEFAULT_SCOPE = "knb-lter-and"
DATACITE_PAGE_SIZE = 1000  # DataCite maximum
HTTP_TIMEOUT_SEC = 60
HTTP_RETRIES = 5
RETRY_BASE_SEC = 5.0
USER_AGENT = "db2bibtex-edi2zotero (+https://github.com/andrewsforestlter/db2bibtex)"

ITEM_TYPE = "dataset"
EDI_TAG_PREFIX = zsync.EDI_TAG_PREFIX  # db2bibtex-sync never adopts items with this tag
DATA_PACKAGE_TYPE = "Data package"
DEFAULT_AUDIT_PATH = "edi_zotero_audit.xlsx"


@dataclass
class Config:
    """Settings for one EDI -> Zotero run."""

    library_id: str
    library_type: str  # 'group' or 'user'
    api_key: str
    scope: str = DEFAULT_SCOPE
    dry_run: bool = True
    audit_path: str = DEFAULT_AUDIT_PATH
    collection_key: Optional[str] = None  # every EDI item is kept in this collection
    collection_name: Optional[str] = None  # ...or in this top-level collection, created if missing
    limit: Optional[int] = None  # cap on items written (creates + updates + adopts)


@dataclass
class Revision:
    """One DataCite record: one revision of one EDI data package."""

    scope_id: str  # "knb-lter-and.12197" -- the package, no revision
    revision: int
    doi: str
    attrs: dict  # DataCite "attributes"

    @property
    def package_id(self) -> str:
        """Full EDI package ID with revision, e.g. knb-lter-and.12197.3."""
        return f"{self.scope_id}.{self.revision}"


@dataclass
class Package:
    """An EDI data package: its newest revision plus every revision's DOI."""

    latest: Revision
    dois: set = field(default_factory=set)  # normalized DOIs of all revisions

    @property
    def scope_id(self) -> str:
        return self.latest.scope_id


@dataclass
class Action:
    """One planned (or applied) change, one audit row."""

    status: str
    package_id: str = ""
    doi: str = ""
    item_key: str = ""
    title: str = ""
    changes: list = field(default_factory=list)
    detail: str = ""
    data: Optional[dict] = None  # payload to write (create/update/adopt)


@dataclass
class Plan:
    """Everything one run decided, before (or after) writing."""

    actions: list = field(default_factory=list)
    skipped_records: list = field(default_factory=list)  # (doi, reason)
    revisions_seen: int = 0
    edi_package_count: Optional[int] = None  # EDI portal's count; None = check unavailable
    collection_note: str = ""  # which collection EDI items are kept in, for the audit

    def counts(self) -> dict:
        """Number of actions per status."""
        out: dict = {}
        for a in self.actions:
            out[a.status] = out.get(a.status, 0) + 1
        return out


def load_config(config_path: "str | Path") -> dict:
    """Read [Zotero] and the optional [EDI] section from db_config.ini.

    Args:
        config_path: Path to a db_config.ini-style file.

    Returns:
        A dict with keys library_id, library_type, api_key, scope,
        collection_key, collection_name (missing settings are None).

    Raises:
        FileNotFoundError: The file could not be read.
    """
    cp = configparser.ConfigParser()
    if not cp.read(config_path):
        raise FileNotFoundError(f"Could not read config file: {config_path}")
    zsec = cp["Zotero"] if cp.has_section("Zotero") else {}
    esec = cp["EDI"] if cp.has_section("EDI") else {}
    return {
        "library_id": zsec.get("library_id"),
        "library_type": zsec.get("library_type"),
        "api_key": zsec.get("api_key"),
        "scope": esec.get("scope") or None,
        "collection_key": esec.get("collection_key") or None,
        "collection_name": esec.get("collection_name") or None,
    }


# Placeholder collection key in a dry-run / pre-create plan for a named
# collection that doesn't exist yet; apply_plan() swaps in the real key.
NEW_COLLECTION = "__NEW_EDI_COLLECTION__"


def resolve_collection(zot, cfg: Config) -> Optional[str]:
    """The collection key every EDI item should be in, or None.

    Returns cfg.collection_key as is; otherwise looks cfg.collection_name up
    among the library's top-level collections and returns its key, or
    NEW_COLLECTION when it doesn't exist yet.

    Raises:
        RuntimeError: Several top-level collections have that name.
    """
    if cfg.collection_key:
        return cfg.collection_key
    if not cfg.collection_name:
        return None
    wanted = cfg.collection_name.strip()
    matches = [
        c["key"] for c in zot.everything(zot.collections_top())
        if (c.get("data") or {}).get("name", "").strip() == wanted
    ]
    if len(matches) > 1:
        raise RuntimeError(
            f"{len(matches)} top-level collections are named '{wanted}' ({', '.join(matches)}) -- "
            "rename one, or pass its key with --collection"
        )
    return matches[0] if matches else NEW_COLLECTION


def _ensure_collection(data: dict, key: Optional[str], changes: list) -> None:
    """Add key to an item's collections if it isn't there yet."""
    if key and key not in data.get("collections", []):
        data.setdefault("collections", []).append(key)
        changes.append("collections")


def scope_tag(scope_id: str) -> str:
    """The tag that ties a Zotero item to a package, e.g. edi:knb-lter-and.12197."""
    return f"{EDI_TAG_PREFIX}{scope_id}"


def edi_scope_ids(data: dict) -> list:
    """The package IDs an item is tagged with (normally zero or one)."""
    return [
        t["tag"][len(EDI_TAG_PREFIX):]
        for t in data.get("tags", [])
        if str(t.get("tag", "")).startswith(EDI_TAG_PREFIX)
    ]


# ---------------------------------------------------------------------------
# DataCite harvest
# ---------------------------------------------------------------------------

def _require_requests() -> None:
    if requests is None:
        raise ZoteroDepsMissingError(
            "requests is required but is not importable. Install it with: pip install -e '.[zotero]'"
        )


def _get_json(session, url: str, params: Optional[dict], progress: Callable[[str], None]) -> dict:
    """GET a DataCite page, retrying 429/5xx and network errors with backoff."""
    for attempt in range(HTTP_RETRIES + 1):
        try:
            resp = session.get(url, params=params, timeout=HTTP_TIMEOUT_SEC)
            if resp.status_code == 429 or resp.status_code >= 500:
                raise RuntimeError(f"HTTP {resp.status_code}")
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:  # noqa: BLE001 -- retried, then re-raised
            if attempt == HTTP_RETRIES:
                raise RuntimeError(f"DataCite request failed: {exc}") from exc
            wait = RETRY_BASE_SEC * 2**attempt
            progress(f"  DataCite request failed ({exc}); retrying in {wait:.0f}s...")
            time.sleep(wait)
    return {}  # pragma: no cover -- loop always returns or raises


def fetch_datacite(scope: str, session=None, progress: Callable[[str], None] = lambda _m: None) -> list:
    """Every DataCite record under EDI's prefix whose identifier names scope.

    Args:
        scope: EDI scope, e.g. "knb-lter-and".
        session: A requests-like session (for tests); one is made if None.
        progress: Progress callback.

    Returns:
        DataCite record dicts ({"id", "attributes", ...}), all pages.
    """
    if session is None:
        session = _session()
    by_doi: dict = {}
    for query in datacite_queries(scope):
        params: Optional[dict] = {
            "prefix": EDI_DOI_PREFIX,
            "query": query,
            "page[size]": DATACITE_PAGE_SIZE,
            "page[cursor]": 1,
        }
        url: Optional[str] = DATACITE_API
        while url:
            body = _get_json(session, url, params, progress)
            page = body.get("data", []) or []
            for record in page:
                by_doi.setdefault(str(record.get("id", "")).lower(), record)
            url = (body.get("links") or {}).get("next") if page else None
            params = None  # the "next" link carries the cursor and every filter
    return list(by_doi.values())


def datacite_queries(scope: str) -> list:
    """The DataCite queries whose union is the scope's records.

    Some EDI registrations (seen 2015-2021) have an empty ``identifiers``
    list, so the landing-page URL phrase query is the one that finds every
    package; the identifier query is kept as a belt-and-braces second net.
    """
    return [f'url:"{scope}"', f"identifiers.identifier:*{scope}*"]


def _session():
    _require_requests()
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    return session


EDI_BROWSE_URL = "https://portal.edirepository.org/nis/identifierbrowse"


def fetch_edi_package_ids(scope: str, session=None, progress: Callable[[str], None] = lambda _m: None) -> Optional[set]:
    """Package IDs (no revision) on EDI's public scope browse page.

    Used only as a completeness check on the DataCite harvest. Returns None
    when the page can't be read, so a portal outage never blocks a run.
    """
    if session is None:
        session = _session()
    try:
        resp = session.get(EDI_BROWSE_URL, params={"scope": scope}, timeout=HTTP_TIMEOUT_SEC)
        resp.raise_for_status()
        ids = set(re.findall(rf"(?<![\w-]){re.escape(scope)}\.(\d+)(?![\d.])", str(resp.text)))
    except Exception as exc:  # noqa: BLE001 -- the check is advisory
        progress(f"  EDI package list unavailable ({exc}); skipping completeness check")
        return None
    if not ids:
        progress("  EDI package list page had no package IDs; skipping completeness check")
        return None
    return {f"{scope}.{i}" for i in ids}


def _package_re(scope: str) -> "re.Pattern":
    # Matches knb-lter-and/12197/3 (PASTA URL) and knb-lter-and.12197.3
    # (package ID), and not a longer scope such as knb-lter-andx.
    return re.compile(rf"(?<![\w-]){re.escape(scope)}[./](\d+)[./](\d+)(?!\d)")


def parse_revision(record: dict, scope: str) -> "tuple[Optional[Revision], str]":
    """Turn one DataCite record into a Revision.

    Returns:
        (revision, "") or (None, reason it was skipped).
    """
    attrs = record.get("attributes", {}) or {}
    doi = zsync.norm_doi(attrs.get("doi") or record.get("id"))
    state = attrs.get("state")
    if state and state != "findable":
        return None, f"DataCite state '{state}'"
    sources = [attrs.get("url") or ""] + [
        i.get("identifier", "") for i in attrs.get("identifiers", []) or []
    ]
    pattern = _package_re(scope)
    for text in sources:
        m = pattern.search(str(text))
        if m:
            return Revision(f"{scope}.{m.group(1)}", int(m.group(2)), doi, attrs), ""
    return None, f"no {scope} package ID in URL/identifiers"


def group_packages(records: list, scope: str) -> "tuple[dict, list]":
    """Group revisions by package and keep the newest.

    Returns:
        ({scope_id: Package}, [(doi, skip reason)]).
    """
    packages: dict = {}
    skipped: list = []
    for record in records:
        rev, reason = parse_revision(record, scope)
        if rev is None:
            doi = (record.get("attributes") or {}).get("doi") or record.get("id", "")
            skipped.append((doi, reason))
            continue
        pkg = packages.get(rev.scope_id)
        if pkg is None:
            packages[rev.scope_id] = Package(latest=rev, dois={rev.doi})
            continue
        pkg.dois.add(rev.doi)
        if rev.revision > pkg.latest.revision:
            pkg.latest = rev
    return packages, skipped


# ---------------------------------------------------------------------------
# DataCite record -> Zotero Dataset fields
# ---------------------------------------------------------------------------

def creators_from_datacite(creators: list) -> list:
    """DataCite creators -> Zotero author creators.

    Uses familyName/givenName when DataCite has them; otherwise a
    "Last, First" name is split on the first comma, and an organization (or
    any name without a comma) becomes a single-field creator.
    """
    out = []
    for c in creators or []:
        family = (c.get("familyName") or "").strip()
        given = (c.get("givenName") or "").strip()
        name = (c.get("name") or "").strip()
        if family and c.get("nameType") != "Organizational":
            out.append({"creatorType": "author", "lastName": family, "firstName": given})
        elif name and "," in name and c.get("nameType") != "Organizational":
            last, first = (p.strip() for p in name.split(",", 1))
            out.append({"creatorType": "author", "lastName": last, "firstName": first})
        elif name:
            out.append({"creatorType": "author", "name": name})
    return out


def _first_title(attrs: dict) -> str:
    titles = attrs.get("titles", []) or []
    main = [t for t in titles if not t.get("titleType")] or titles
    return zsync.norm_text(main[0].get("title")) if main else ""


def _abstract(attrs: dict) -> str:
    descs = attrs.get("descriptions", []) or []
    abstracts = [d for d in descs if d.get("descriptionType") == "Abstract"] or descs
    return str(abstracts[0].get("description") or "").strip() if abstracts else ""


def _publisher(attrs: dict) -> str:
    pub = attrs.get("publisher")
    if isinstance(pub, dict):  # DataCite JSON with publisher=true / schema 4.5
        pub = pub.get("name")
    return zsync.norm_text(pub)


def dataset_fields(rev: Revision) -> dict:
    """The EDI-owned Zotero field values for a package's newest revision.

    Only non-empty values are returned (see the module docstring);
    ``creators`` is always present.
    """
    attrs = rev.attrs
    rights = (attrs.get("rightsList") or [{}])[0].get("rights", "")
    candidates = {
        "title": _first_title(attrs),
        "creators": creators_from_datacite(attrs.get("creators", [])),
        "date": str(attrs.get("publicationYear") or ""),
        "DOI": rev.doi,
        "url": attrs.get("url") or "",
        "identifier": rev.package_id,
        "versionNumber": str(rev.revision),
        "repository": _publisher(attrs),
        "type": DATA_PACKAGE_TYPE,
        "abstractNote": _abstract(attrs),
        "language": attrs.get("language") or "",
        "rights": rights or "",
    }
    return {k: v for k, v in candidates.items() if k == "creators" or v}


def apply_dataset_fields(data: dict, wanted: dict, scope_id: str) -> list:
    """Write EDI-owned values (and the package tag) into an item in place.

    Args:
        data: The item's data dict, already a Dataset.
        wanted: dataset_fields() output.
        scope_id: Package ID without revision, for the edi: tag.

    Returns:
        Names of the fields that changed.
    """
    changed = []
    for name, value in wanted.items():
        if name == "creators":
            if value and zsync.creators_key(value) != zsync.creators_key(data.get("creators", [])):
                data["creators"] = value
                changed.append("creators")
        elif name == "DOI" and zsync.norm_doi(data.get(name)) == zsync.norm_doi(value):
            continue  # DOIs are case-insensitive; keep the existing spelling
        elif zsync.norm_text(data.get(name)) != zsync.norm_text(value):
            data[name] = value
            changed.append(name)
    tag = scope_tag(scope_id)
    tags = data.setdefault("tags", [])
    if not any(t.get("tag") == tag for t in tags):
        tags.append({"tag": tag})
        changed.append("tags")
    return changed


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------

def _url_scope_ids(data: dict, scope: str) -> set:
    """Package IDs named in an item's URL / identifier fields."""
    pattern = _package_re(scope)
    out = set()
    for name in ("url", "identifier", "extra"):
        for m in pattern.finditer(str(data.get(name) or "")):
            out.add(f"{scope}.{m.group(1)}")
    return out


def build_plan(
    lib: "zsync.Library", packages: dict, template: dict, cfg: Config, collection: Optional[str] = None
) -> Plan:
    """Decide what to do for every package and every tagged Zotero item.

    Args:
        lib: zotero_sync.scan_library() result.
        packages: group_packages() result.
        template: zot.item_template("dataset").
        cfg: Run settings.
        collection: resolve_collection() result (defaults to cfg.collection_key).
    """
    collection = collection or cfg.collection_key
    plan = Plan()
    tagged: dict = {}  # scope_id -> [key]
    by_doi: dict = {}  # doi -> [untagged key]
    by_url: dict = {}  # scope_id -> [untagged key]
    for key, data in lib.parents.items():
        sids = edi_scope_ids(data)
        for sid in sids:
            tagged.setdefault(sid, []).append(key)
        if sids:
            continue
        doi = zsync.item_doi(data)
        if doi:
            by_doi.setdefault(doi, []).append(key)
        for sid in _url_scope_ids(data, cfg.scope):
            by_url.setdefault(sid, []).append(key)

    for sid in sorted(packages, key=lambda s: int(s.rsplit(".", 1)[1])):
        pkg = packages[sid]
        rev = pkg.latest
        wanted = dataset_fields(rev)
        base = dict(package_id=rev.package_id, doi=rev.doi, title=wanted.get("title", "")[:150])
        keys = sorted(set(tagged.get(sid, [])))
        if len(keys) > 1:
            plan.actions.append(Action("duplicate", detail=f"tagged on {', '.join(keys)} -- merge in Zotero", **base))
            continue
        if keys:
            current = lib.parents[keys[0]]
            data = copy.deepcopy(current)
            converted = data.get("itemType") != ITEM_TYPE
            if converted:
                data = zsync.convert_type(data, copy.deepcopy(template))
            changes = apply_dataset_fields(data, wanted, sid)
            _ensure_collection(data, collection, changes)
            if converted:
                changes.insert(0, f"itemType ({current.get('itemType')} -> {ITEM_TYPE})")
            status = "update" if changes else "unchanged"
            plan.actions.append(Action(status, item_key=keys[0], changes=changes, data=data if changes else None, **base))
            continue

        matches = sorted(
            {k for d in pkg.dois for k in by_doi.get(d, [])} | set(by_url.get(sid, []))
        )
        if len(matches) > 1:
            plan.actions.append(Action("duplicate", detail=f"untagged items {', '.join(matches)} all match -- merge in Zotero, then rerun", **base))
            continue
        if matches:
            key = matches[0]
            if key in lib.pub_ids_by_parent:
                pids = ", ".join(lib.pub_ids_by_parent[key])
                plan.actions.append(Action(
                    "ltermeta-conflict", item_key=key,
                    detail=f"linked to LTERMETA publication_id {pids} (db2bibtex-sync owns it) -- not touched",
                    **base,
                ))
                continue
            current = lib.parents[key]
            data = zsync.convert_type(copy.deepcopy(current), copy.deepcopy(template))
            changes = apply_dataset_fields(data, wanted, sid)
            _ensure_collection(data, collection, changes)
            if current.get("itemType") != ITEM_TYPE:
                changes.insert(0, f"itemType ({current.get('itemType')} -> {ITEM_TYPE})")
            plan.actions.append(Action("adopt", item_key=key, changes=changes, data=data, **base))
            continue

        data = copy.deepcopy(template)
        changes = apply_dataset_fields(data, wanted, sid)
        _ensure_collection(data, collection, changes)
        plan.actions.append(Action("create", changes=changes, data=data, **base))

    for sid, keys in sorted(tagged.items()):
        if sid not in packages:
            for key in keys:
                plan.actions.append(Action(
                    "not-on-edi", package_id=sid, item_key=key,
                    title=zsync.norm_text(lib.parents[key].get("title"))[:150],
                    detail="tagged package not found in DataCite -- kept",
                ))
    return plan


# ---------------------------------------------------------------------------
# Writing and audit
# ---------------------------------------------------------------------------

def apply_plan(zot, plan: Plan, cfg: Config, progress: Callable[[str], None]) -> None:
    """Write the plan's creates/updates/adopts; updates statuses in place."""
    todo = [a for a in plan.actions if a.status in ("create", "update", "adopt")]
    if cfg.limit is not None:
        for a in todo[cfg.limit:]:
            a.detail = (a.detail + "; " if a.detail else "") + f"not written (--limit {cfg.limit})"
        todo = todo[: cfg.limit]
    done = {"create": "created", "update": "updated", "adopt": "adopted"}
    if any(NEW_COLLECTION in (a.data or {}).get("collections", []) for a in todo):
        key = create_collection(zot, cfg.collection_name or "", progress)
        for a in todo:
            cols = a.data.get("collections", [])
            a.data["collections"] = [key if c == NEW_COLLECTION else c for c in cols]
    progress(f"Writing {len(todo)} item(s) to Zotero...")
    for a, (ok, info) in zip(todo, zsync._post(zot, [a.data for a in todo])):
        if ok:
            a.item_key = info
            a.status = done[a.status]
        else:
            a.detail = (a.detail + "; " if a.detail else "") + info
            a.status = "error"


def create_collection(zot, name: str, progress: Callable[[str], None]) -> str:
    """Create a top-level collection and return its key.

    Raises:
        RuntimeError: The API did not report the collection as created.
    """
    resp = zot.create_collections([{"name": name}])
    created = (resp or {}).get("successful", {}).get("0")
    if not created:
        raise RuntimeError(f"could not create collection '{name}': {(resp or {}).get('failed')}")
    key = created.get("key") or (created.get("data") or {}).get("key")
    progress(f"Created collection '{name}' ({key})")
    return key


STATUS_ORDER = [
    "error", "create", "created", "adopt", "adopted", "update", "updated",
    "missing-from-datacite", "ltermeta-conflict", "duplicate", "not-on-edi", "unchanged",
]
NOT_A_PACKAGE_ROW = {"not-on-edi", "missing-from-datacite"}


def write_audit_xlsx(plan: Plan, path: str, cfg: Config) -> None:
    """Write the actions / skipped / summary sheets."""
    zsync._require_openpyxl()
    wb = zsync.Workbook()
    order = {s: i for i, s in enumerate(STATUS_ORDER)}
    actions = sorted(plan.actions, key=lambda a: (order.get(a.status, 99), a.package_id))
    zsync._sheet(
        wb, "actions",
        ["status", "package_id", "doi", "item_key", "title", "changed_fields", "detail"],
        [[a.status, a.package_id, a.doi, a.item_key, a.title, ", ".join(a.changes), a.detail] for a in actions],
        [18, 24, 44, 12, 60, 40, 60],
        first=True,
    )
    zsync._sheet(wb, "skipped_datacite", ["doi", "reason"], [list(s) for s in plan.skipped_records], [44, 60])
    summary = [
        ["mode", "dry run (nothing written)" if cfg.dry_run else "live"],
        ["scope", cfg.scope],
        ["DataCite revisions harvested", plan.revisions_seen],
        ["packages (newest revision each)", sum(1 for a in plan.actions if a.status not in NOT_A_PACKAGE_ROW)],
        ["packages listed on the EDI portal",
         "check unavailable" if plan.edi_package_count is None else plan.edi_package_count],
        ["collection", plan.collection_note or "(none)"],
    ]
    summary += [[k, v] for k, v in sorted(plan.counts().items())]
    zsync._sheet(wb, "summary", ["item", "value"], summary, [40, 40])
    wb.save(path)


def run(cfg: Config, progress_callback: Callable[[str], None] = print, session=None) -> Plan:
    """Harvest DataCite, plan, write unless dry_run, and write the audit.

    Args:
        cfg: Run settings.
        progress_callback: Progress messages.
        session: Optional requests-like session for the DataCite calls.
    """
    zot = zsync.get_client(cfg)
    zsync._require_openpyxl()

    progress_callback(f"Harvesting {cfg.scope} DOIs from DataCite (prefix {EDI_DOI_PREFIX})...")
    records = fetch_datacite(cfg.scope, session=session, progress=progress_callback)
    packages, skipped = group_packages(records, cfg.scope)
    progress_callback(f"DataCite: {len(records)} revisions -> {len(packages)} packages ({len(skipped)} skipped)")
    if not packages:
        raise RuntimeError(f"DataCite returned no {cfg.scope} packages -- refusing to continue")

    edi_ids = fetch_edi_package_ids(cfg.scope, session=session, progress=progress_callback)
    missing = sorted(edi_ids - set(packages), key=lambda s: int(s.rsplit(".", 1)[1])) if edi_ids else []
    if edi_ids is not None:
        progress_callback(f"EDI portal lists {len(edi_ids)} packages; {len(missing)} not found in DataCite")

    collection = resolve_collection(zot, cfg)
    if collection == NEW_COLLECTION:
        note = f"'{cfg.collection_name}' (new -- " + ("would be created)" if cfg.dry_run else "created)")
    elif collection:
        note = f"'{cfg.collection_name}' ({collection})" if cfg.collection_name else collection
    else:
        note = ""
    if note:
        progress_callback(f"Collection: {note}")

    progress_callback("Scanning the Zotero library...")
    lib = zsync.scan_library(zot, progress_callback)
    plan = build_plan(lib, packages, zot.item_template(ITEM_TYPE), cfg, collection)
    plan.collection_note = note
    plan.skipped_records = skipped
    plan.revisions_seen = len(records)
    plan.edi_package_count = len(edi_ids) if edi_ids is not None else None
    for sid in missing:
        plan.actions.append(Action(
            "missing-from-datacite", package_id=sid,
            detail="listed on the EDI portal but no DataCite record found -- not imported; check its DOI with EDI",
        ))
    progress_callback(f"Plan: {plan.counts()}")

    if not cfg.dry_run:
        apply_plan(zot, plan, cfg, progress_callback)
        progress_callback(f"Done: {plan.counts()}")

    write_audit_xlsx(plan, cfg.audit_path, cfg)
    progress_callback(f"Wrote audit workbook {cfg.audit_path}")
    if cfg.dry_run:
        progress_callback("Dry run only -- nothing was written. Review the audit, then rerun with --live.")
    return plan

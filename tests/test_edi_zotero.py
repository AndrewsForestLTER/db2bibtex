"""Tests for db2bibtex.edi_zotero: DataCite parsing, revision grouping,
field mapping, planning and writing. DataCite and pyzotero are mocked."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from openpyxl import load_workbook

from db2bibtex import edi_zotero as edi
from db2bibtex import zotero_sync as zsync

DATASET_TEMPLATE = {
    "itemType": "dataset", "title": "", "creators": [], "abstractNote": "", "identifier": "",
    "type": "", "versionNumber": "", "date": "", "repository": "", "repositoryLocation": "",
    "format": "", "DOI": "", "url": "", "language": "", "rights": "", "extra": "",
    "tags": [], "collections": [], "relations": {},
}


def _record(pkg: int, rev: int, doi: str | None = None, **attrs) -> dict:
    a = {
        "doi": doi or f"10.6073/pasta/{pkg}r{rev}",
        "identifiers": [{"identifier": f"https://pasta.lternet.edu/package/eml/knb-lter-and/{pkg}/{rev}", "identifierType": "URL"}],
        "url": f"https://portal.edirepository.org/nis/mapbrowse?packageid=knb-lter-and.{pkg}.{rev}",
        "creators": [{"name": "Doe, John", "givenName": "John", "familyName": "Doe", "nameType": "Personal"},
                     {"name": "Andrews Forest LTER", "nameType": "Organizational"}],
        "titles": [{"title": f"Package {pkg}"}],
        "publisher": "Environmental Data Initiative",
        "publicationYear": 2020 + rev,
        "descriptions": [{"description": "An abstract.", "descriptionType": "Abstract"}],
        "language": "en",
        "state": "findable",
    }
    a.update(attrs)
    return {"id": a["doi"], "attributes": a}


def _cfg(**kw) -> edi.Config:
    return edi.Config(library_id="1", library_type="group", api_key="k", **kw)


def _lib(parents: dict, pub_ids: dict | None = None) -> zsync.Library:
    return zsync.Library(parents=parents, pub_ids_by_parent=pub_ids or {})


def _plan(records: list, parents: dict, pub_ids: dict | None = None, **cfg) -> edi.Plan:
    packages, _ = edi.group_packages(records, "knb-lter-and")
    return edi.build_plan(_lib(parents, pub_ids), packages, dict(DATASET_TEMPLATE), _cfg(**cfg))


# --- DataCite parsing -------------------------------------------------------

def test_parse_revision_from_identifier_and_url():
    rev, reason = edi.parse_revision(_record(12197, 3), "knb-lter-and")
    assert reason == ""
    assert (rev.scope_id, rev.revision, rev.package_id) == ("knb-lter-and.12197", 3, "knb-lter-and.12197.3")


def test_parse_revision_rejects_other_scope_and_longer_scope():
    rec = _record(1, 1)
    rec["attributes"]["identifiers"] = [{"identifier": "https://pasta.lternet.edu/package/eml/knb-lter-andx/1/1"}]
    rec["attributes"]["url"] = "https://portal.edirepository.org/nis/mapbrowse?packageid=knb-lter-msp.1.1"
    rev, reason = edi.parse_revision(rec, "knb-lter-and")
    assert rev is None and "no knb-lter-and package ID" in reason


def test_parse_revision_skips_non_findable():
    rev, reason = edi.parse_revision(_record(1, 1, state="registered"), "knb-lter-and")
    assert rev is None and "registered" in reason


def test_group_packages_keeps_newest_revision_and_all_dois():
    packages, skipped = edi.group_packages([_record(5, 2), _record(5, 10), _record(5, 9), _record(7, 1)], "knb-lter-and")
    assert skipped == []
    assert packages["knb-lter-and.5"].latest.revision == 10  # numeric, not string, max
    assert packages["knb-lter-and.5"].dois == {"10.6073/pasta/5r2", "10.6073/pasta/5r10", "10.6073/pasta/5r9"}
    assert set(packages) == {"knb-lter-and.5", "knb-lter-and.7"}


def _resp(data, next_link=None):
    r = MagicMock(status_code=200)
    r.json.return_value = {"data": data, "links": {"next": next_link} if next_link else {}}
    return r


def test_fetch_datacite_unions_url_and_identifier_queries_following_next_links():
    session = MagicMock()
    no_ids = _record(3, 2, identifiers=[])  # the 2015-2021 registrations with no identifiers
    session.get.side_effect = [
        _resp([_record(1, 1)], "https://api.datacite.org/dois?page%5Bcursor%5D=abc"),
        _resp([no_ids]),
        _resp([_record(1, 1), _record(2, 1)]),  # identifier query: overlaps, no no_ids
    ]
    records = edi.fetch_datacite("knb-lter-and", session=session)
    assert sorted(r["id"] for r in records) == ["10.6073/pasta/1r1", "10.6073/pasta/2r1", "10.6073/pasta/3r2"]
    calls = session.get.call_args_list
    assert calls[0].kwargs["params"]["prefix"] == "10.6073"
    assert calls[0].kwargs["params"]["query"] == 'url:"knb-lter-and"'
    assert calls[1].kwargs["params"] is None
    assert calls[2].kwargs["params"]["query"] == "identifiers.identifier:*knb-lter-and*"


def test_fetch_edi_package_ids_parses_browse_page_and_is_advisory():
    session = MagicMock()
    page = MagicMock(text="<a>knb-lter-and.5485</a> <a>knb-lter-and.12197</a> knb-lter-andx.9 knb-lter-and.1.4")
    session.get.return_value = page
    assert edi.fetch_edi_package_ids("knb-lter-and", session=session) == {"knb-lter-and.5485", "knb-lter-and.12197"}
    session.get.side_effect = RuntimeError("portal down")
    assert edi.fetch_edi_package_ids("knb-lter-and", session=session) is None


# --- field mapping ----------------------------------------------------------

def test_creators_from_datacite_variants():
    out = edi.creators_from_datacite([
        {"givenName": "John", "familyName": "Doe", "nameType": "Personal"},
        {"name": "Kennedy, Adam M"},  # no split names: split on comma
        {"name": "Andrews Forest LTER", "nameType": "Organizational"},
        {"name": "Plato"},
    ])
    assert out == [
        {"creatorType": "author", "lastName": "Doe", "firstName": "John"},
        {"creatorType": "author", "lastName": "Kennedy", "firstName": "Adam M"},
        {"creatorType": "author", "name": "Andrews Forest LTER"},
        {"creatorType": "author", "name": "Plato"},
    ]


def test_dataset_fields_maps_revision_and_drops_empty():
    rev, _ = edi.parse_revision(_record(12197, 3, publisher={"name": "EDI"}, language=None), "knb-lter-and")
    f = edi.dataset_fields(rev)
    assert f["identifier"] == "knb-lter-and.12197.3"
    assert f["versionNumber"] == "3"
    assert f["date"] == "2023"
    assert f["repository"] == "EDI"
    assert f["type"] == "Data package"
    assert "language" not in f and "rights" not in f


# --- planning ---------------------------------------------------------------

def test_plan_creates_dataset_with_tag_and_collection():
    plan = _plan([_record(1, 1)], {}, collection_key="COLL1")
    (a,) = plan.actions
    assert a.status == "create"
    assert a.data["itemType"] == "dataset"
    assert {"tag": "edi:knb-lter-and.1"} in a.data["tags"]
    assert a.data["collections"] == ["COLL1"]
    assert a.data["DOI"] == "10.6073/pasta/1r1"


def test_plan_updates_tagged_item_to_new_revision_keeping_user_tags():
    old = _plan([_record(1, 1)], {}).actions[0].data
    old.update({"key": "K1", "version": 7, "tags": old["tags"] + [{"tag": "hydrology"}]})
    plan = _plan([_record(1, 1), _record(1, 2)], {"K1": old})
    (a,) = plan.actions
    assert a.status == "update"
    assert set(a.changes) == {"DOI", "url", "identifier", "versionNumber", "date"}
    assert a.data["key"] == "K1" and a.data["version"] == 7
    assert {"tag": "hydrology"} in a.data["tags"]


def test_plan_unchanged_when_tagged_item_matches():
    data = _plan([_record(1, 1)], {}).actions[0].data
    data.update({"key": "K1", "version": 1})
    assert [a.status for a in _plan([_record(1, 1)], {"K1": data}).actions] == ["unchanged"]


def test_plan_adopts_untagged_item_with_old_revision_doi_and_converts_type():
    item = {"key": "J1", "version": 3, "itemType": "document", "title": "x", "creators": [],
            "extra": "DOI: 10.6073/pasta/1r1", "tags": [{"tag": "keep"}], "collections": ["C"], "relations": {}}
    plan = _plan([_record(1, 1), _record(1, 2)], {"J1": item})
    (a,) = plan.actions
    assert a.status == "adopt"
    assert a.data["itemType"] == "dataset" and a.data["key"] == "J1"
    assert a.data["DOI"] == "10.6073/pasta/1r2"
    assert a.changes[0] == "itemType (document -> dataset)"
    assert {"tag": "keep"} in a.data["tags"] and a.data["collections"] == ["C"]


def test_plan_adopt_ignores_doi_case():
    item = {"key": "D1", "version": 1, "itemType": "dataset", "title": "Package 1", "creators": [],
            "DOI": "10.6073/PASTA/1R1", "tags": []}
    (a,) = _plan([_record(1, 1)], {"D1": item}).actions
    assert a.status == "adopt"
    assert "DOI" not in a.changes and a.data["DOI"] == "10.6073/PASTA/1R1"


def test_plan_adopts_by_landing_page_url():
    item = {"key": "W1", "version": 1, "itemType": "webpage", "title": "x", "creators": [],
            "url": "https://portal.edirepository.org/nis/mapbrowse?packageid=knb-lter-and.1.1", "tags": []}
    assert [a.status for a in _plan([_record(1, 4)], {"W1": item}).actions] == ["adopt"]


def test_plan_reports_ltermeta_linked_match_without_touching():
    item = {"key": "L1", "version": 1, "itemType": "journalArticle", "DOI": "10.6073/pasta/1r1", "tags": []}
    (a,) = _plan([_record(1, 1)], {"L1": item}, {"L1": ["4242"]}).actions
    assert a.status == "ltermeta-conflict" and a.data is None and "4242" in a.detail


def test_plan_reports_duplicates_and_not_on_edi():
    t = [{"tag": "edi:knb-lter-and.1"}]
    parents = {
        "A": {"key": "A", "itemType": "dataset", "tags": t},
        "B": {"key": "B", "itemType": "dataset", "tags": t},
        "Z": {"key": "Z", "itemType": "dataset", "title": "Gone", "tags": [{"tag": "edi:knb-lter-and.99"}]},
    }
    statuses = {a.package_id: a.status for a in _plan([_record(1, 1)], parents).actions}
    assert statuses == {"knb-lter-and.1.1": "duplicate", "knb-lter-and.99": "not-on-edi"}


# --- collection -----------------------------------------------------------------

def test_default_is_main_library_with_no_collection(monkeypatch, tmp_path):
    zot = _zot([])
    monkeypatch.setattr(zsync, "get_client", lambda cfg: zot)
    plan = edi.run(_cfg(dry_run=False, audit_path=str(tmp_path / "a.xlsx")),
                   progress_callback=lambda m: None, session=_session([_record(1, 1)]))
    assert edi.Config("1", "group", "k").collection_name is None
    zot.collections_top.assert_not_called()
    zot.create_collections.assert_not_called()
    assert zot.create_items.call_args.args[0][0]["collections"] == []
    assert plan.collection_note == ""


def test_example_config_leaves_collection_unset():
    from pathlib import Path
    example = Path(__file__).resolve().parents[1] / "db_config.ini.example"
    cfg = edi.load_config(example)
    assert cfg["scope"] == "knb-lter-and"
    assert cfg["collection_name"] is None and cfg["collection_key"] is None

def test_plan_adds_existing_tagged_item_to_collection_keeping_others():
    data = _plan([_record(1, 1)], {}).actions[0].data
    data.update({"key": "K1", "version": 1, "collections": ["OTHER"]})
    (a,) = _plan([_record(1, 1)], {"K1": data}, collection_key="EDICOLL").actions
    assert a.status == "update" and a.changes == ["collections"]
    assert a.data["collections"] == ["OTHER", "EDICOLL"]
    # already in it -> unchanged
    data["collections"] = ["EDICOLL"]
    assert [x.status for x in _plan([_record(1, 1)], {"K1": data}, collection_key="EDICOLL").actions] == ["unchanged"]


def _zot_with_collections(names):
    zot = MagicMock()
    zot.collections_top.return_value = [{"key": f"C{i}", "data": {"name": n}} for i, n in enumerate(names)]
    zot.everything.side_effect = lambda x: x
    return zot


def test_resolve_collection_by_name_key_or_new():
    zot = _zot_with_collections(["Other", "EDI Data Packages"])
    assert edi.resolve_collection(zot, _cfg(collection_name="EDI Data Packages")) == "C1"
    assert edi.resolve_collection(zot, _cfg(collection_name="Missing")) == edi.NEW_COLLECTION
    assert edi.resolve_collection(zot, _cfg(collection_key="KEY1", collection_name="Other")) == "KEY1"
    assert edi.resolve_collection(zot, _cfg()) is None


def test_resolve_collection_refuses_ambiguous_name():
    zot = _zot_with_collections(["EDI", "EDI"])
    with pytest.raises(RuntimeError, match="2 top-level collections"):
        edi.resolve_collection(zot, _cfg(collection_name="EDI"))


def test_run_dry_run_new_collection_is_not_created(monkeypatch, tmp_path):
    zot = _zot([])
    zot.collections_top.return_value = []
    zot.everything.side_effect = lambda x: x
    monkeypatch.setattr(zsync, "get_client", lambda cfg: zot)
    plan = edi.run(_cfg(collection_name="EDI Data Packages", audit_path=str(tmp_path / "a.xlsx")),
                   progress_callback=lambda m: None, session=_session([_record(1, 1)]))
    zot.create_collections.assert_not_called()
    assert "would be created" in plan.collection_note


def test_run_live_creates_collection_and_files_items_in_it(monkeypatch, tmp_path):
    zot = _zot([])
    zot.collections_top.return_value = []
    zot.everything.side_effect = lambda x: x
    zot.create_collections.return_value = {"successful": {"0": {"key": "NEWKEY"}}}
    monkeypatch.setattr(zsync, "get_client", lambda cfg: zot)
    edi.run(_cfg(dry_run=False, collection_name="EDI Data Packages", audit_path=str(tmp_path / "a.xlsx")),
            progress_callback=lambda m: None, session=_session([_record(1, 1), _record(2, 1)]))
    zot.create_collections.assert_called_once_with([{"name": "EDI Data Packages"}])
    written = zot.create_items.call_args.args[0]
    assert [d["collections"] for d in written] == [["NEWKEY"], ["NEWKEY"]]


# --- sync guard ---------------------------------------------------------------

def test_db2bibtex_sync_never_adopts_edi_items():
    lib = _lib({"E1": {"key": "E1", "itemType": "dataset", "title": "Title 1", "date": "2020",
                       "DOI": "10.1000/1", "tags": [{"tag": "edi:knb-lter-and.1"}]}})
    adopt, only = zsync.match_unlinked(lib, {"1": {"title": "Title 1", "pub_year": "2020", "doi": "10.1000/1"}}, set())
    assert adopt == {}
    assert "edi2zotero" in only[0].reason


# --- run ----------------------------------------------------------------------

def _zot(parents: list):
    zot = MagicMock()
    zot.items.return_value = parents
    zot.item_template.return_value = dict(DATASET_TEMPLATE)
    zot.create_items.side_effect = lambda chunk: {"successful": {str(i): {"key": f"N{i}"} for i in range(len(chunk))}}
    return zot


def _session(records, edi_page="knb-lter-and.1 knb-lter-and.2"):
    """DataCite returns records for every query; the EDI browse page lists edi_page."""
    session = MagicMock()

    def get(url, params=None, timeout=None):
        if url == edi.EDI_BROWSE_URL:
            return MagicMock(text=edi_page)
        return _resp(records)

    session.get.side_effect = get
    return session


def test_run_dry_run_writes_nothing(monkeypatch, tmp_path):
    zot = _zot([])
    monkeypatch.setattr(zsync, "get_client", lambda cfg: zot)
    audit = tmp_path / "a.xlsx"
    plan = edi.run(_cfg(audit_path=str(audit)), progress_callback=lambda m: None, session=_session([_record(1, 1), _record(2, 1)]))
    assert plan.counts() == {"create": 2}
    zot.create_items.assert_not_called()
    wb = load_workbook(audit)
    assert wb.sheetnames == ["actions", "skipped_datacite", "summary"]


def test_run_live_respects_limit(monkeypatch, tmp_path):
    zot = _zot([])
    monkeypatch.setattr(zsync, "get_client", lambda cfg: zot)
    plan = edi.run(_cfg(dry_run=False, limit=1, audit_path=str(tmp_path / "a.xlsx")),
                   progress_callback=lambda m: None, session=_session([_record(1, 1), _record(2, 1)]))
    assert plan.counts() == {"created": 1, "create": 1}
    assert len(zot.create_items.call_args.args[0]) == 1


def test_run_reports_packages_missing_from_datacite(monkeypatch, tmp_path):
    monkeypatch.setattr(zsync, "get_client", lambda cfg: _zot([]))
    plan = edi.run(_cfg(audit_path=str(tmp_path / "a.xlsx")), progress_callback=lambda m: None,
                   session=_session([_record(1, 1)], edi_page="knb-lter-and.1 knb-lter-and.5485"))
    assert plan.counts() == {"create": 1, "missing-from-datacite": 1}
    assert plan.edi_package_count == 2
    summary = dict(load_workbook(tmp_path / "a.xlsx")["summary"].iter_rows(values_only=True))
    assert summary["packages (newest revision each)"] == 1
    assert summary["packages listed on the EDI portal"] == 2


def test_run_refuses_empty_harvest(monkeypatch, tmp_path):
    monkeypatch.setattr(zsync, "get_client", lambda cfg: _zot([]))
    with pytest.raises(RuntimeError, match="no knb-lter-and packages"):
        edi.run(_cfg(audit_path=str(tmp_path / "a.xlsx")), progress_callback=lambda m: None, session=_session([]))

import pytest

from cvgruplac_json.affiliation import apply_evidence, group_evidence, resolve_groups


def aff(s):
    return {"name": s}


@pytest.mark.parametrize(
    "g,c,expected",
    [
        ("AB", "A", "A"),
        ("AB", "B", "B"),
        ("AB", "AB", "AB"),
        ("AB", "AC", "A"),
        ("AB", "C", "C"),
        ("AB", "", ""),
        ("A", "", "A"),
        ("A", "AC", "A"),
        ("A", "C", "A"),
        ("", "C", "C"),
        ("", "", ""),
    ],
)
def test_matrix(g, c, expected):
    result = resolve_groups([aff(x) for x in c], {"G": [aff(x) for x in g]})
    assert {a["name"] for a in result["affiliations"]} == set(expected)


def test_root_and_period():
    gr = {"col": "G", "institutions": [{"name": x, "status": "Avalado"} for x in "AB"]}
    rec = {"authors": [{"id": "X", "affiliations": [aff("A")]}]}
    evidence = group_evidence(gr, rec, {"X": [("G", 2010, 2020)]}, 2015)
    assert len(evidence["X"]) == 2
    assert not group_evidence(gr, rec, {"X": [("G", 2010, 2020)]}, 2021)
    result = apply_evidence(rec, {"G": evidence}, [{"id": "X", "affiliations": [aff("C")]}])
    assert result["authors"][0]["affiliations"] == [aff("C")]
    assert rec["authors"][0]["affiliations"] == [aff("A")]


def test_intersection_preserves_ror():
    a = {"name": "A", "ror": {"id": "https://ror.org/03bp5hc83"}}
    result = resolve_groups([aff("A")], {"G": [a, aff("B")]})
    assert result["affiliations"] == [a]


def test_workers_affiliations(tmp_path, gruplac, cvlacs):
    import gzip
    import json

    from cvgruplac_json.cli import main

    gruplac["institutions"] = [{"name": x, "status": "Avalado"} for x in "AB"]
    cvlacs[0]["works"][0]["authors"][0]["affiliations"] = [aff("A"), aff("C")]
    g = tmp_path / "g"
    c = tmp_path / "c"
    g.mkdir()
    c.mkdir()
    (g / "gruplac_COL0000001.json").write_text(json.dumps(gruplac))
    for cv in cvlacs:
        (c / f"cvlac_{cv['cod_rh']}.json").write_text(json.dumps(cv))
    results = []
    for workers in (1, 2):
        out = tmp_path / f"out{workers}"
        assert main(["--gruplac", str(g), "--cvlac", str(c), "--out", str(out), "--products", "--workers", str(workers)]) == 0
        with gzip.open(out / "products.jsonl.gz", "rt") as f:
            results.append(sorted(map(json.loads, f), key=lambda x: x["id"]))
    assert results[0] == results[1]
    article = next(x for x in results[0] if x["title"] == gruplac["works"][0]["title"] and x["groups"])
    a = next(a for a in article["record"]["authors"] if a["id"] == cvlacs[0]["cod_rh"])
    assert a["affiliations"] == [aff("A")]
    assert a["affiliation_resolution"]["cvlac_status"] == "available"


def test_group_and_institution_distinct():
    group = {"name": "A", "id": "COL0000001", "types": [{"type": "group"}]}
    result = resolve_groups([], {"G": [group, aff("A")]})
    assert result["affiliations"] == [group, aff("A")]


def test_distinct_group_ids():
    groups = [{"name": "A", "id": i, "types": [{"type": "group"}]} for i in ("COL0000001", "COL0000002")]
    assert resolve_groups(groups, {})["affiliations"] == groups


def test_group_only_cv_is_institutionally_empty():
    group = {"name": "Group", "id": "COL0000001", "types": [{"type": "group"}]}
    result = resolve_groups([group], {"G": [aff("A"), aff("B")]})
    assert result["cvlac_status"] == "empty"
    assert result["affiliations"] == [group]


def test_preserve_existing_group_on_merged_author():
    group = {"name": "Group", "id": "COL0000001", "types": [{"type": "group"}]}
    rec = {"authors": [{"id": "X", "affiliations": [group, aff("B")]}]}
    result = apply_evidence(rec, {"G": {"X": [aff("A")]}}, [])
    assert result["authors"][0]["affiliations"] == [group, aff("A")]


def test_missing_affiliations_are_distinct_from_empty_and_unavailable():
    record = {"authors": [{"id": "X"}]}
    groups = {"G": {"X": [aff("A"), aff("B")]}}
    available_author = {"id": "X"}
    missing = apply_evidence(record, groups, [available_author])["authors"][0]["affiliation_resolution"]
    empty = apply_evidence(record, groups, [{**available_author, "affiliations": []}])["authors"][0]["affiliation_resolution"]
    unavailable = apply_evidence(record, groups, [])["authors"][0]["affiliation_resolution"]

    assert missing["cvlac_status"] == "missing_affiliations"
    assert empty["cvlac_status"] == "empty"
    assert unavailable["cvlac_status"] == "unavailable"
    assert missing["decisions"]["G"]["unresolved"]
    assert not empty["decisions"]["G"]["unresolved"]
    assert unavailable["decisions"]["G"]["unresolved"]


def test_groups_each_use_original_cvlac_and_order_is_irrelevant():
    group_one, group_two = [aff("A"), aff("B")], [aff("D")]
    first = resolve_groups([aff("A"), aff("C")], {"G1": group_one, "G2": group_two})
    second = resolve_groups([aff("A"), aff("C")], {"G2": group_two, "G1": group_one})

    assert first == second
    assert first["affiliations"] == [aff("A"), aff("D")]


def test_conflicting_rors_do_not_match_by_name():
    cv = {"name": "A", "id": "03bp5hc83"}
    other = {"name": "A", "id": "02n1kk574"}
    result = resolve_groups([cv], {"G": [other, aff("B")]})

    assert result["affiliations"] == [cv]
    assert result["decisions"]["G"]["rule"] == "cvlac_retained"


def test_group_institutions_include_listed_institutions_with_endorsement_status():
    group = {
        "col": "G",
        "institutions": [{"name": "A", "status": "Avalado"}, {"name": "B", "status": "No Avalado"}],
    }
    rec = {"authors": [{"id": "X"}]}
    evidence = group_evidence(group, rec, {"X": [("G", 2010, 2020)]}, 2015)

    assert evidence["X"] == group["institutions"]
    assert resolve_groups([], {"G": evidence["X"]})["affiliations"] == []


def test_thesis_institution_survives_unresolved_group_attribution():
    thesis = {"name": "T", "gruplac": {"provenance": "gruplac thesis"}}
    inferred = {"name": "A", "gruplac": {"provenance": "gruplac institutions"}}
    rec = {"authors": [{"id": "X", "affiliations": [thesis, inferred]}]}
    result = apply_evidence(rec, {"G": {"X": [aff("A"), aff("B")]}}, [])
    author = result["authors"][0]

    assert author["affiliations"] == [thesis]
    assert author["affiliation_resolution"]["thesis_affiliations"] == [thesis]
    assert author["affiliation_resolution"]["decisions"]["G"]["unresolved"]


def test_doi_linked_member_missing_from_group_byline_receives_attribution(gruplac, cvlacs):
    from cvgruplac_json import link
    from cvgruplac_json.products import product_lines

    group_article = gruplac["works"][0]
    ana, beto = cvlacs
    for record in (group_article, ana["works"][0], beto["works"][0]):
        record["doi"] = "10.1000/affiliation"
    beto["works"][0]["year_published"] = 2017
    gruplac["members"][1]["end"]["year"] = 2020
    gruplac["institutions"] = [aff("A"), aff("B")]
    group_article["authors"] = group_article["authors"][:1]
    beto["works"][0]["authors"][0]["affiliations"] = [aff("B"), aff("C")]
    link([gruplac], cvlacs)

    lines, _ = product_lines([gruplac], cvlacs)
    article = next(row for row in lines if row["title"] == group_article["title"] and row["groups"])
    author = next(entry for entry in article["record"]["authors"] if entry["id"] == beto["cod_rh"])

    assert author["affiliations"] == [aff("B")]
    assert author["affiliation_resolution"]["decisions"][gruplac["col"]]["rule"] == "intersection"

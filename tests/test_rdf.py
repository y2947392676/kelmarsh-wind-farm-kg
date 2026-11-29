"""Tests for the RDF version of the graph: export, round trip, SHACL shapes and SPARQL queries.

Run:  python -m pytest -q
They need only the files in the repository (no raw Kelmarsh data).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import kg_rdf  # noqa: E402
from export_rdf import compare, graph_from_rdf  # noqa: E402
from kg_common import load_graph  # noqa: E402


@pytest.fixture(scope="module")
def G():
    return load_graph()


@pytest.fixture(scope="module")
def small(G):
    """Kelmarsh 6 with all its events and the observations of one alarm day (2021-02-05)."""
    keep = {n for n, d in G.nodes(data=True)
            if d["type"] in ("Turbine", "Signal", "Component", "EventCode")
            or (d["type"] == "Event" and n.startswith("event:Kelmarsh_6:"))
            or (d["type"] == "Observation" and n.startswith("obs:Kelmarsh_6:2021-02-05T"))}
    return G.subgraph(keep).copy()


def _shacl(path):
    import gzip
    import rdflib
    from pyshacl import validate
    g = rdflib.Graph()
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        g.parse(data=fh.read(), format="nt")
    shapes = rdflib.Graph().parse(kg_rdf.SHAPES, format="turtle")
    conforms, _, text = validate(g, shacl_graph=shapes, inference="none")
    return conforms, text


def test_ontology_and_shapes_parse():
    import rdflib
    ont = rdflib.Graph().parse(kg_rdf.ONTOLOGY, format="turtle")
    shapes = rdflib.Graph().parse(kg_rdf.SHAPES, format="turtle")
    owl_class = rdflib.URIRef("http://www.w3.org/2002/07/owl#Class")
    classes = {str(c) for c in ont.subjects(rdflib.RDF.type, owl_class)}
    for t in kg_rdf.NODE_PROPS:                       # every node type of the graph is a class
        assert kg_rdf.KM + t in classes
    assert len(shapes) > 50


def test_round_trip_is_lossless(small, tmp_path):
    p = tmp_path / "small.nt.gz"
    kg_rdf.write_ntriples(small, p)
    assert compare(small, graph_from_rdf(p)) == []


def test_compare_detects_a_changed_value(small, tmp_path):
    p = tmp_path / "small.nt.gz"
    kg_rdf.write_ntriples(small, p)
    H = graph_from_rdf(p)
    obs = next(n for n, d in H.nodes(data=True) if d["type"] == "Observation")
    H.nodes[obs]["value"] += 1.0
    assert compare(small, H) != []


def test_export_is_byte_identical(small, tmp_path):
    a, b = tmp_path / "a.nt.gz", tmp_path / "b.nt.gz"
    kg_rdf.write_ntriples(small, a)
    kg_rdf.write_ntriples(small, b)
    assert a.read_bytes() == b.read_bytes()


def test_export_rejects_unmapped_property(small, tmp_path):
    H = small.copy()
    sig = next(n for n, d in H.nodes(data=True) if d["type"] == "Signal")
    H.nodes[sig]["colour"] = "red"
    with pytest.raises(ValueError, match="without an RDF mapping"):
        kg_rdf.write_ntriples(H, tmp_path / "x.nt.gz")


def test_export_rejects_edge_with_other_source_row(small, tmp_path):
    H = small.copy()
    u, v, k = next((u, v, k) for u, v, k in H.edges(keys=True) if k == "HAS_CODE")
    H.edges[u, v, k]["source_line"] += 1
    with pytest.raises(ValueError, match="provenance rule"):
        kg_rdf.write_ntriples(H, tmp_path / "x.nt.gz")


def test_shacl_conforms(small, tmp_path):
    p = tmp_path / "small.nt.gz"
    kg_rdf.write_ntriples(small, p)
    conforms, text = _shacl(p)
    assert conforms, text


@pytest.mark.parametrize("break_it, expected", [
    ("status", "Only Stop and Warning"),
    ("code", "exactly one existing EventCode"),
])
def test_shacl_finds_broken_records(small, tmp_path, break_it, expected):
    H = small.copy()
    ev = next(n for n, d in H.nodes(data=True) if d["type"] == "Event")
    if break_it == "status":
        H.nodes[ev]["status"] = "Informational"
    else:
        H.remove_edges_from([(u, v, k) for u, v, k in H.out_edges(ev, keys=True) if k == "HAS_CODE"])
    p = tmp_path / "broken.nt.gz"
    kg_rdf.write_ntriples(H, p)
    conforms, text = _shacl(p)
    assert not conforms and expected in text


def test_sparql_answers_equal_networkx_answers(G):
    import sparql_queries
    if not kg_rdf.NT_EXPORT.exists():
        kg_rdf.write_ntriples(G)
    results = sparql_queries.cross_check(G, kg_rdf.open_store())
    assert all(r == "identical" for _, r, _ in results), results
    assert {name: rows for name, _, rows in results}["Q2 code 1050"] == 10


def test_query_files_run_unchanged():
    """The .rq files are complete queries: they run as written (example parameters)."""
    st = kg_rdf.open_store()
    for name in ("q1", "q2", "q2_counts", "q3", "q3_events"):
        rows = kg_rdf.select(st, kg_rdf.load_query(name))
        assert rows, name


def test_q3_alarms_in_the_same_second_open_separately(G):
    """Kelmarsh 6 has two alarms at 2021-02-05 08:40:36 (lines 863 and 864): each opens by its
    own id, both give the same window, and SPARQL agrees with NetworkX for each."""
    import queries as nxq
    import sparql_queries as sq
    st = kg_rdf.open_store()
    same = sq.events_at(st, 6, "2021-02-05 08:40:36")
    assert [e["event_id"] for e in same] == ["event:Kelmarsh_6:L863", "event:Kelmarsh_6:L864"]
    for eid in ("event:Kelmarsh_6:L863", "event:Kelmarsh_6:L864"):
        wide, _, long = sq.sq3(st, event_id=eid)
        assert set(long["event_id"]) == {eid} and len(wide) == 9
        nx_wide, note = nxq.q3(G, event_id=eid)
        assert note.startswith(f"Event {eid} ") and "same second" in note
        assert sq._same(wide, nx_wide, ["time"]) is None

"""Tests for the RDF version of the graph: export, round trip, SHACL shapes and SPARQL queries.

Run:  python -m pytest -q
They need only the files in the repository (no raw Kelmarsh data).

测试 RDF 导出、往返还原、SHACL 形状及 SPARQL 查询，仅依赖仓库中的文件。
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


# Most tests use a small subgraph (one turbine, one day) so they run in seconds; the two SPARQL
# tests at the end use the full committed export.
# 大部分测试使用小子图（一台风机、一天），几秒即可完成；最后两个 SPARQL 测试使用版本库中的完整导出。
@pytest.fixture(scope="module")
def small(G):
    """Kelmarsh 6 with all its events and the observations of one alarm day (2021-02-05). / Kelmarsh 6 的全部事件及 2021-02-05 告警日的观测。"""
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


# Constraint: the ontology and the shapes are valid Turtle, and every node type used by the
# exporter is declared as a class (no type exists only in code).
# 约束：本体和形状文件是合法的 Turtle，导出器用到的每种节点类型都在本体中声明为类（没有只存在于代码里的类型）。
def test_ontology_and_shapes_parse():
    import rdflib
    ont = rdflib.Graph().parse(kg_rdf.ONTOLOGY, format="turtle")
    shapes = rdflib.Graph().parse(kg_rdf.SHAPES, format="turtle")
    owl_class = rdflib.URIRef("http://www.w3.org/2002/07/owl#Class")
    classes = {str(c) for c in ont.subjects(rdflib.RDF.type, owl_class)}
    for t in kg_rdf.NODE_PROPS:                       # every node type of the graph is a class / 图谱中每个节点类型均对应一个类。
        assert kg_rdf.KM + t in classes
    assert len(shapes) > 50


# Constraint: graph -> RDF -> graph gives back every node, edge and property unchanged.
# 约束：图 -> RDF -> 图 能原样还原每个节点、边和属性。
def test_round_trip_is_lossless(small, tmp_path):
    p = tmp_path / "small.nt.gz"
    kg_rdf.write_ntriples(small, p)
    assert compare(small, graph_from_rdf(p)) == []


# Guard for the test above: compare() must really notice a change, otherwise "lossless" proves nothing.
# 对上一个测试的保护：compare() 必须真能发现改动，否则“无损”什么也证明不了。
def test_compare_detects_a_changed_value(small, tmp_path):
    p = tmp_path / "small.nt.gz"
    kg_rdf.write_ntriples(small, p)
    H = graph_from_rdf(p)
    obs = next(n for n, d in H.nodes(data=True) if d["type"] == "Observation")
    H.nodes[obs]["value"] += 1.0
    assert compare(small, H) != []


# Constraint: exporting the same graph twice gives the same bytes (sorted triples, fixed gzip header),
# so a changed file in git always means changed data.
# 约束：同一图谱导出两次字节完全相同（三元组排序、gzip 文件头固定），因此版本库里文件有变化就一定是数据有变化。
def test_export_is_byte_identical(small, tmp_path):
    a, b = tmp_path / "a.nt.gz", tmp_path / "b.nt.gz"
    kg_rdf.write_ntriples(small, a)
    kg_rdf.write_ntriples(small, b)
    assert a.read_bytes() == b.read_bytes()


# Constraint: a property without an RDF mapping stops the export instead of being dropped silently.
# 约束：没有 RDF 映射的属性会让导出报错，而不是被静默丢弃。
def test_export_rejects_unmapped_property(small, tmp_path):
    H = small.copy()
    sig = next(n for n, d in H.nodes(data=True) if d["type"] == "Signal")
    H.nodes[sig]["colour"] = "red"
    with pytest.raises(ValueError, match="without an RDF mapping"):
        kg_rdf.write_ntriples(H, tmp_path / "x.nt.gz")


# Constraint: a CSV relationship whose source row differs from its endpoint's row breaks the
# provenance rule of write_ntriples and must be refused.
# 约束：来自 CSV 的关系如果来源行与其端点不同，就违反了 write_ntriples 的溯源规则，必须拒绝。
def test_export_rejects_edge_with_other_source_row(small, tmp_path):
    H = small.copy()
    u, v, k = next((u, v, k) for u, v, k in H.edges(keys=True) if k == "HAS_CODE")
    H.edges[u, v, k]["source_line"] += 1
    with pytest.raises(ValueError, match="provenance rule"):
        kg_rdf.write_ntriples(H, tmp_path / "x.nt.gz")


# Constraint: the exported data conforms to rdf/shapes.ttl.
# 约束：导出的数据符合 rdf/shapes.ttl。
def test_shacl_conforms(small, tmp_path):
    p = tmp_path / "small.nt.gz"
    kg_rdf.write_ntriples(small, p)
    conforms, text = _shacl(p)
    assert conforms, text


# Constraint: the shapes are not empty promises; a record with a status outside Stop/Warning or an
# Event without its code is reported, with the message written in shapes.ttl.
# 约束：形状确实起作用；状态不是 Stop/Warning 的记录、或缺少代码的事件都会被报告，并给出 shapes.ttl 中的提示信息。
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


# Constraint: for every planned example, SPARQL and NetworkX return the same table; Q2 1050 has
# 10 events (the number quoted in the report).
# 约束：每个预设示例中 SPARQL 与 NetworkX 返回相同的表；Q2 代码 1050 共 10 条事件（报告中引用的数字）。
def test_sparql_answers_equal_networkx_answers(G):
    import sparql_queries
    if not kg_rdf.NT_EXPORT.exists():
        kg_rdf.write_ntriples(G)
    results = sparql_queries.cross_check(G, kg_rdf.open_store())
    assert all(r == "identical" for _, r, _ in results), results
    assert {name: rows for name, _, rows in results}["Q2 code 1050"] == 10


# Constraint: each .rq file runs as written and returns rows, so it can be pasted into any SPARQL tool.
# 约束：每个 .rq 文件按原样运行都能返回结果，可以直接粘贴到任何 SPARQL 工具中。
def test_query_files_run_unchanged():
    """The .rq files are complete queries: they run as written (example parameters). / 每个 .rq 文件都包含可直接运行的查询和示例参数。"""
    st = kg_rdf.open_store()
    for name in ("q1", "q2", "q2_counts", "q3", "q3_events"):
        rows = kg_rdf.select(st, kg_rdf.load_query(name))
        assert rows, name


def test_q3_alarms_in_the_same_second_open_separately(G):
    """Kelmarsh 6 has two alarms at 2021-02-05 08:40:36 (lines 863 and 864): each opens by its
    own id, both give the same window, and SPARQL agrees with NetworkX for each.

    分别按 ID 打开 08:40:36 的两条告警，检查时间窗一致以及两种实现的结果一致。
    """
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

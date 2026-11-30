"""Validate the RDF graph against the SHACL shapes (rdf/shapes.ttl) and run the checks that
SHACL Core cannot express (identifier uniqueness, reified links match stored links).

Usage:  python validate_shacl.py
Input:  output/rdf/kelmarsh_task1.nt.gz (export_rdf.py), rdf/shapes.ttl, rdf/ontology.ttl
Output: output/checks/shacl_report.ttl (full W3C validation report), output/checks/shacl_report.md

The graph is validated in parts so that memory stays small: one part with every node except
the observations, then one part per turbine and day with that day's observations and their
source rows (plus the turbines, signals and components they point to). Every triple of the
file is validated exactly once as data; the context copies only make sh:class checks possible.

按 SHACL 形状校验 RDF 图，并额外检查标识符唯一性和实体化关系的一致性。

为了控制内存，图被分块校验：一块是除观测外的所有节点，然后每台风机每天一块（当天的观测及其
来源行，加上它们指向的风机、信号和部件）。文件中的每个三元组都恰好作为数据校验一次；
上下文副本只是为了让 sh:class 检查能找到被指向节点的类型。
"""
from __future__ import annotations

import gzip
import time
from collections import defaultdict

from kg_common import OUT_DIR
from kg_rdf import KD, KM, NT_EXPORT, ONTOLOGY, PROV, SHAPES, open_store, select

CHECK_DIR = OUT_DIR / "checks"
HAS_EVENT = f"<{KM}hasEvent>"
DERIVED = f"<{PROV}wasDerivedFrom>"


def _subject(line: str) -> str:
    return line[1:line.index(">")]


# split_parts -> (base lines, context lines, {"Kelmarsh_6:2021-02-05": lines}).
# Observation IRIs contain turbine and timestamp, so the turbine-day key is read from the IRI
# text itself; a SourceRow goes to the day of the observation that cites it.
# split_parts -> (基础部分, 上下文, {"Kelmarsh_6:2021-02-05": 各行})。观测 IRI 中含有风机和时间戳，
# 所以直接从 IRI 文本中读出“风机-日期”键；SourceRow 归入引用它的观测所在的那一天。
def split_parts(path=NT_EXPORT):
    """Group the N-Triples lines: base part, context lines, and one part per turbine-day. / 将 N-Triples 按基础部分、公用上下文和每台风机每天的数据分组。"""
    base, days, rows = [], defaultdict(list), defaultdict(list)
    row_day = {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            s = _subject(line)
            if s.startswith(KD + "obs/"):
                key = s[len(KD) + 4:].rsplit(":", 1)[0][:-9]      # 'Kelmarsh_6:2021-02-05' / 风机和告警日期的组合键示例。
                days[key].append(line)
                if f" {DERIVED} " in line:
                    row_day[line.rsplit("<", 1)[1].split(">")[0]] = key
            elif s.startswith(KD + "row/"):
                rows[s].append(line)
            else:
                base.append(line)
    for r, lines in rows.items():
        (days[row_day[r]] if r in row_day else base).extend(lines)
    ctx_subjects = {s for s in (_subject(l) for l in base)
                    if s.startswith((KD + "turbine/", KD + "signal/", KD + "component/"))}
    ctx_rows = {l.rsplit("<", 1)[1].split(">")[0] for l in base
                if _subject(l) in ctx_subjects and f" {DERIVED} " in l}
    # context: turbines/signals/components without their HAS_EVENT links (events are not in the day parts)
    # 上下文包含风机、信号和部件；按日数据不含事件，因此在此省略 HAS_EVENT 边。
    context = [l for l in base if (_subject(l) in ctx_subjects and f" {HAS_EVENT} " not in l)
               or _subject(l) in ctx_rows]
    return base, context, days


# validate_part: pyshacl on one part. inference="none": the data already states every type
# explicitly, and no RDFS reasoning keeps the result predictable and fast.
# validate_part：对一块数据运行 pyshacl。inference="none"：数据已显式写明所有类型，
# 不做 RDFS 推理，结果可预期且速度快。
def validate_part(lines, shapes, ont):
    import rdflib
    from pyshacl import validate
    g = rdflib.Graph()
    g.parse(data="".join(lines), format="nt")
    conforms, report_graph, text = validate(g, shacl_graph=shapes, ont_graph=ont, inference="none",
                                            advanced=False, allow_warnings=False)
    return conforms, report_graph, text, len(g)


def extra_checks():
    """Checks outside SHACL Core, as SPARQL over the whole graph (Oxigraph). / 通过 Oxigraph 在完整图谱上执行 SHACL Core 无法表达的检查。"""
    # Each query counts problems; 0 is the expected answer. Uniqueness uses GROUP BY/HAVING
    # (a self-join over 414k identifiers was far too slow).
    # 每个查询统计问题数，期望结果都是 0。唯一性检查用 GROUP BY/HAVING（对 41.4 万个标识符做自连接太慢）。
    st = open_store()
    res = []
    q = """SELECT (COUNT(*) AS ?n) WHERE { SELECT ?id WHERE { ?x dcterms:identifier ?id }
           GROUP BY ?id HAVING (COUNT(DISTINCT ?x) > 1) }"""
    res.append(("identifier used by more than one node", select(st, q)[0]["n"]))
    q = """SELECT (COUNT(*) AS ?n) WHERE { ?s km:measuresOn ?c .
           FILTER NOT EXISTS { ?st rdf:subject ?s ; rdf:predicate km:measuresOn ; rdf:object ?c } }"""
    res.append(("MEASURES_ON link without its reified source statement", select(st, q)[0]["n"]))
    q = """SELECT (COUNT(*) AS ?n) WHERE { ?st a rdf:Statement ; rdf:subject ?s ; rdf:predicate ?p ; rdf:object ?o .
           FILTER NOT EXISTS { ?s ?p ?o } }"""
    res.append(("reified statement whose link is not in the graph", select(st, q)[0]["n"]))
    q = """SELECT (COUNT(*) AS ?n) WHERE { ?x a ?t . FILTER(STRSTARTS(STR(?x), STR(kd:)))
           FILTER(?t NOT IN (km:Turbine, km:Signal, km:Component, km:EventCode, km:Event,
                             km:Observation, km:SourceRow, rdf:Statement)) }"""
    res.append(("data node with a type outside the schema", select(st, q)[0]["n"]))
    q = """SELECT (COUNT(*) AS ?n) WHERE { SELECT ?t ?s ?time WHERE { ?o a km:Observation ;
           sosa:hasFeatureOfInterest ?t ; sosa:observedProperty ?s ; sosa:resultTime ?time . }
           GROUP BY ?t ?s ?time HAVING (COUNT(?o) > 1) }"""
    res.append(("two observations for the same turbine, signal and time", select(st, q)[0]["n"]))
    q = """SELECT (COUNT(*) AS ?n) WHERE { ?e a km:Event ; km:start ?a ; km:end ?b . FILTER(?b < ?a) }"""
    res.append(("event that ends before it starts", select(st, q)[0]["n"]))
    return res


def main():
    import rdflib
    t0 = time.time()
    shapes = rdflib.Graph().parse(SHAPES, format="turtle")
    ont = rdflib.Graph().parse(ONTOLOGY, format="turtle")
    base, context, days = split_parts()
    n_lines = len(base) + sum(len(v) for v in days.values())
    report = rdflib.Graph()
    results = []
    conforms, rg, text, n = validate_part(base, shapes, ont)
    report += rg
    results.append(("all nodes except observations", n, conforms))
    failed_days = []
    for i, key in enumerate(sorted(days)):
        ok, rg, text, n = validate_part(days[key] + context, shapes, ont)
        if not ok:
            failed_days.append(key)
            report += rg
        if (i + 1) % 25 == 0:
            print(f"  {i + 1}/{len(days)} turbine-days validated ({time.time() - t0:.0f} s)")
    results.append((f"observations: {len(days)} turbine-days", sum(len(v) for v in days.values()),
                    not failed_days))
    SH = rdflib.Namespace("http://www.w3.org/ns/shacl#")
    violations = list(report.subjects(rdflib.RDF.type, SH.ValidationResult))
    extra = extra_checks()
    CHECK_DIR.mkdir(parents=True, exist_ok=True)
    report.serialize(CHECK_DIR / "shacl_report.ttl", format="turtle")
    md = ["# SHACL validation of the RDF graph", "",
          f"Shapes: `rdf/shapes.ttl` (W3C SHACL Core, validated with pyshacl). Data: "
          f"`output/rdf/kelmarsh_task1.nt.gz`, {n_lines:,} triples, every triple validated once (context copies of turbines, signals and components not counted).", "",
          "| Part | Triples validated | Conforms |", "|---|---|---|"]
    md += [f"| {p} | {n:,} | {'yes' if c else 'NO'} |" for p, n, c in results]
    md += ["", f"SHACL violations: **{len(violations)}** (details: `output/checks/shacl_report.ttl`)"]
    if failed_days:
        md.append(f"Turbine-days with violations: {', '.join(failed_days[:20])}")
    md += ["", "## Checks outside SHACL Core (SPARQL over the whole graph)", "",
           "| Check | Problems |", "|---|---|"]
    md += [f"| {name} | {n} |" for name, n in extra]
    md += ["", f"Run time {time.time() - t0:.0f} s."]
    (CHECK_DIR / "shacl_report.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))
    # Non-zero exit when SHACL or any extra check finds a problem.
    # SHACL 或任一额外检查发现问题时以非零退出码结束。
    if violations or any(n for _, n in extra):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

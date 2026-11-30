"""RDF version of the Task 1 graph: namespaces, IRIs, export to N-Triples and the SPARQL store.

The NetworkX graph (build.py) stays the build format. This module writes the same nodes,
relationships and properties as RDF that reuses W3C vocabularies (SOSA/SSN, PROV-O, SKOS),
see rdf/ontology.ttl. Nothing is added or dropped: export_rdf.py --verify rebuilds the
NetworkX graph from the RDF file and compares it with the original.

Task 1 的 RDF 映射、IRI、N-Triples 导出和 SPARQL 存储。以 NetworkX 图为构建格式，复用 W3C 词表表达同一批节点、关系和属性。

Mapping in one table (details in rdf/ontology.ttl):
  Observation  -> sosa:Observation; value = sosa:hasSimpleResult, time = sosa:resultTime
  HAS_OBSERVATION Turbine->Observation -> written reversed as Observation sosa:hasFeatureOfInterest Turbine
  OF_SIGNAL    -> sosa:observedProperty (Signal is a sosa:ObservableProperty)
  EventCode    -> skos:Concept in km:StatusCodeScheme (skos:notation = the code number)
  source_file/source_line -> prov:wasDerivedFrom a km:SourceRow (one IRI per CSV line)
  MEASURES_ON  -> km:measuresOn plus an rdf:Statement that holds its own source row, evidence and
                  justification (it comes from the manual table, not from the row of an endpoint)
映射一览（细节见 rdf/ontology.ttl）：
  观测 -> sosa:Observation；数值用 sosa:hasSimpleResult，时间用 sosa:resultTime；
  HAS_OBSERVATION（风机->观测）反向写成 观测 sosa:hasFeatureOfInterest 风机；
  OF_SIGNAL -> sosa:observedProperty（信号是 sosa:ObservableProperty）；
  事件代码 -> km:StatusCodeScheme 中的 skos:Concept（skos:notation 为代码数字）；
  来源文件/来源行 -> prov:wasDerivedFrom 指向 km:SourceRow（每个 CSV 行一个 IRI）；
  MEASURES_ON -> km:measuresOn，另写一个 rdf:Statement 保存它自己的来源行、证据类型和理由
  （它来自人工映射表，而不是某个端点所在的行）。

Why reuse SOSA / PROV-O / SKOS: they are W3C vocabularies that other tools already understand,
so the graph is interoperable without inventing a private schema for observations, provenance
and code lists. Only what they do not cover (Turbine, Event, hasEvent ...) is in the km: namespace.
为什么复用 SOSA / PROV-O / SKOS：它们是 W3C 词表，其他工具可以直接理解，不必为观测、来源和
代码表自创一套模式；只有它们不覆盖的部分（风机、事件、hasEvent 等）放在 km: 命名空间。
"""
from __future__ import annotations

import gzip
import io
from pathlib import Path
from urllib.parse import quote, unquote

from kg_common import OUT_DIR, ROOT

RDF_DIR = ROOT / "rdf"
ONTOLOGY = RDF_DIR / "ontology.ttl"
SHAPES = RDF_DIR / "shapes.ttl"
QUERY_DIR = RDF_DIR / "queries"
RDF_OUT = OUT_DIR / "rdf"
NT_EXPORT = RDF_OUT / "kelmarsh_task1.nt.gz"

BASE = "https://github.com/y2947392676/kelmarsh-wind-farm-kg/"
KM = BASE + "ontology#"          # classes and properties / 类和属性的词表。
KD = BASE + "id/"                # data (one IRI per node, source row and reified link) / 每个节点、源数据行和实体化关系各有一个 IRI。
SOSA = "http://www.w3.org/ns/sosa/"
PROV = "http://www.w3.org/ns/prov#"
SKOS = "http://www.w3.org/2004/02/skos/core#"
DCT = "http://purl.org/dc/terms/"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
RDFS = "http://www.w3.org/2000/01/rdf-schema#"
XSD = "http://www.w3.org/2001/XMLSchema#"

PREFIXES = {"km": KM, "kd": KD, "sosa": SOSA, "prov": PROV, "skos": SKOS, "dcterms": DCT,
            "rdf": RDF, "rdfs": RDFS, "xsd": XSD}
SPARQL_PREFIXES = "".join(f"PREFIX {p}: <{ns}>\n" for p, ns in PREFIXES.items())

# graph id prefix -> IRI path segment
# 将图谱 ID 的前缀映射为 IRI 路径段。
_ID_KIND = {"turbine": "turbine", "signal": "signal", "component": "component",
            "code": "code", "event": "event", "obs": "obs"}


def node_iri(nid: str) -> str:
    """'obs:Kelmarsh_6:2021-02-05T08:30:00:power' -> <.../id/obs/Kelmarsh_6:2021-02-05T08:30:00:power>. / 将带风机、时间和信号的观测 ID 转为观测 IRI。"""
    kind, rest = nid.split(":", 1)
    return f"{KD}{_ID_KIND[kind]}/{quote(rest, safe=':-_.~')}"


# iri_to_node_id is the exact inverse of node_iri; export_rdf.py --verify uses it to rebuild
# the NetworkX graph from the RDF file. quote()/unquote() keep ':' readable but escape spaces.
# iri_to_node_id 是 node_iri 的严格逆运算；export_rdf.py --verify 用它从 RDF 文件重建 NetworkX 图。
# quote()/unquote() 保留可读的 ':'，同时转义空格等字符。
def iri_to_node_id(iri: str) -> str:
    kind, rest = iri[len(KD):].split("/", 1)
    return f"{kind}:{unquote(rest)}"


# row_iri: one IRI per (file, line), e.g. .../id/row/Status_Kelmarsh_6_....csv/L842.
# Many facts share a line (an Event and its HAS_EVENT/HAS_CODE edges), so the SourceRow is
# written once and referenced many times.
# row_iri：每个（文件, 行号）一个 IRI，例如 .../id/row/Status_Kelmarsh_6_....csv/L842。
# 很多事实共用一行（事件及其 HAS_EVENT/HAS_CODE 边），所以 SourceRow 只写一次、多次引用。
def row_iri(source_file: str, source_line: int) -> str:
    return f"{KD}row/{quote(source_file, safe='-_.~')}/L{int(source_line)}"


# link_iri: IRI of the rdf:Statement that describes one MEASURES_ON link (reification).
# link_iri：描述一条 MEASURES_ON 关系的 rdf:Statement 的 IRI（实体化表示）。
def link_iri(rel: str, u: str, v: str) -> str:
    return f"{KD}link/{rel.lower()}/{quote(u, safe=':-_.~')}/{quote(v, safe=':-_.~')}"


def to_xsd_datetime(text: str) -> str:
    """Greenbyte 'YYYY-MM-DD hh:mm:ss' (file header: Time zone: UTC) -> xsd:dateTime in UTC. / 将以 UTC 记录的 Greenbyte 时间转换为 UTC 的 xsd:dateTime。"""
    return text.replace(" ", "T") + "Z"


def from_xsd_datetime(text: str) -> str:
    return text.rstrip("Z").replace("T", " ")


# ------------------------------------------------------------------ N-Triples writing
# N-Triples 写出
def _lit(value, dtype: str | None = None) -> str:
    s = str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
    return f'"{s}"' if dtype is None else f'"{s}"^^<{XSD}{dtype}>'


def _iri(x: str) -> str:
    return f"<{x}>"


class _Writer:
    def __init__(self, fh):
        self.fh, self.n = fh, 0

    def t(self, s: str, p: str, o: str):
        self.fh.write(f"{s} {p} {o} .\n")
        self.n += 1


# node type -> {property: (predicate, datatype or None)}; every property must be listed here
# 按节点类型设置各属性的谓词和数据类型映射。
NODE_PROPS = {
    "Turbine": {"name": (RDFS + "label", None), "model": (KM + "model", None),
                "greenbyte_file_id": (KM + "greenbyteFileId", None),
                "time_zone": (KM + "timeZone", None),
                "property_source_lines": (KM + "propertySourceLines", None)},
    "Signal": {"name": (RDFS + "label", None), "unit": (KM + "unit", None),
               "scada_column": (KM + "scadaColumn", None),
               "column_index": (KM + "columnIndex", "nonNegativeInteger")},
    "Component": {"name": (RDFS + "label", None)},
    "EventCode": {"code": (KM + "code", "integer"), "message": (SKOS + "prefLabel", None)},
    "Event": {"start": (KM + "start", "dateTime"), "end": (KM + "end", "dateTime"),
              "duration": (KM + "duration", None), "status": (KM + "status", None),
              "starts_in_scope": (KM + "startsInScope", "boolean")},
    "Observation": {"time": (SOSA + "resultTime", "dateTime"),
                    "value": (SOSA + "hasSimpleResult", "double")},
}
_BASE_PROPS = {"type", "source_file", "source_line"}

# relationship -> (predicate, reversed?, endpoint whose source row the relationship shares)
# 为关系指定谓词、方向及共享来源行的端点。
EDGE_MAP = {
    "HAS_OBSERVATION": (SOSA + "hasFeatureOfInterest", True, "target"),
    "OF_SIGNAL": (SOSA + "observedProperty", False, "source"),
    "HAS_EVENT": (KM + "hasEvent", False, "target"),
    "HAS_CODE": (KM + "hasCode", False, "source"),
    "MEASURES_ON": (KM + "measuresOn", False, None),      # reified with its own source row / 将带独立来源行的关系表示为资源。
}


# _value_literal: typed literal for one property. repr(float) is used for doubles because it is
# the shortest text that reads back to the identical float, so the round trip is exact.
# _value_literal：为一个属性生成带类型的字面量。double 用 repr(float)，因为它是能读回完全相同
# 浮点数的最短文本，往返转换不会有误差。
def _value_literal(prop: str, value, dtype):
    if dtype == "dateTime":
        return _lit(to_xsd_datetime(value), dtype)
    if dtype == "boolean":
        return _lit("true" if value else "false", dtype)
    if dtype == "double":
        return _lit(repr(float(value)), dtype)
    if dtype in ("integer", "nonNegativeInteger"):
        return _lit(int(value), dtype)
    return _lit(value)


def write_ntriples(G, path: Path = NT_EXPORT) -> dict:
    """Write the graph as gzip N-Triples. Raises if a property, relationship type or
    relationship source row does not follow the mapping above (nothing is silently dropped).

    写出 gzip N-Triples，若属性、关系类型或来源行违反映射规则则报错。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    rows_written: set[str] = set()
    a = _iri(RDF + "type")
    derived = _iri(PROV + "wasDerivedFrom")
    ident = _iri(DCT + "identifier")
    # sorted output, no file name and mtime=0 in the gzip header: the same graph always gives
    # a byte-identical file
    # 排序后写出，并固定 gzip 时间戳、清除文件名，同一图谱会生成字节一致的文件。
    with open(path, "wb") as out, \
            gzip.GzipFile(filename="", mode="wb", fileobj=out, compresslevel=6, mtime=0) as raw, \
            io.TextIOWrapper(raw, encoding="utf-8", newline="\n") as fh:
        w = _Writer(fh)

        # row(): emit the SourceRow triples the first time a line is cited, then just reuse its IRI.
        # row()：某一行第一次被引用时写出 SourceRow 的三元组，之后只复用其 IRI。
        def row(source_file, source_line):
            r = row_iri(source_file, source_line)
            if r not in rows_written:
                rows_written.add(r)
                w.t(_iri(r), a, _iri(KM + "SourceRow"))
                w.t(_iri(r), _iri(KM + "sourceFile"), _lit(source_file))
                w.t(_iri(r), _iri(KM + "sourceLine"), _lit(int(source_line), "positiveInteger"))
            return _iri(r)

        # Nodes: rdf:type, dcterms:identifier (the original graph id, kept for traceability and for
        # the round trip), prov:wasDerivedFrom (source row), then the mapped properties.
        # A property with no mapping stops the export (raise) instead of being dropped silently.
        # 节点：写 rdf:type、dcterms:identifier（原图谱 ID，用于追溯和往返验证）、prov:wasDerivedFrom
        # （来源行），再写映射后的属性。没有映射的属性会让导出直接报错，而不是被静默丢掉。
        for nid in sorted(G.nodes):
            d = G.nodes[nid]
            ntype = d["type"]
            unknown = set(d) - _BASE_PROPS - set(NODE_PROPS[ntype])
            if unknown:
                raise ValueError(f"{nid}: properties without an RDF mapping: {sorted(unknown)}")
            s = _iri(node_iri(nid))
            w.t(s, a, _iri(KM + ntype))
            w.t(s, ident, _lit(nid))
            w.t(s, derived, row(d["source_file"], d["source_line"]))
            for prop, (pred, dtype) in NODE_PROPS[ntype].items():
                if prop in d:
                    w.t(s, _iri(pred), _value_literal(prop, d[prop], dtype))
            if ntype == "EventCode":
                w.t(s, _iri(SKOS + "notation"), _lit(int(d["code"])))
                w.t(s, _iri(SKOS + "inScheme"), _iri(KM + "StatusCodeScheme"))

        # Edges. For the four CSV relationships the edge's source row is the row of one endpoint
        # (an Event's HAS_CODE comes from the Event's own Status line), so writing it again would
        # only repeat a fact; the code checks that this rule really holds and raises otherwise.
        # MEASURES_ON has its own row in the manual table, so it is reified as an rdf:Statement.
        # 边。四种来自 CSV 的关系，其来源行就是某个端点的来源行（事件的 HAS_CODE 来自该事件自己的
        # Status 行），再写一遍只是重复；代码会核对这条规则确实成立，不成立就报错。
        # MEASURES_ON 在人工映射表里有自己的行，因此实体化为 rdf:Statement。
        for u, v, rel, d in sorted(G.edges(keys=True, data=True)):
            if rel not in EDGE_MAP:
                raise ValueError(f"relationship type without an RDF mapping: {rel}")
            pred, reverse, shares = EDGE_MAP[rel]
            subj, obj = (v, u) if reverse else (u, v)
            w.t(_iri(node_iri(subj)), _iri(pred), _iri(node_iri(obj)))
            if shares is not None:
                owner = G.nodes[v if shares == "target" else u]
                if (owner["source_file"], owner["source_line"]) != (d["source_file"], d["source_line"]) \
                        or d.get("evidence") != "csv_field" or set(d) - {"type", "source_file", "source_line", "evidence"}:
                    raise ValueError(f"{u} -{rel}-> {v}: source row or properties differ from the provenance rule")
            else:
                st = _iri(link_iri(rel, u, v))
                w.t(st, a, _iri(RDF + "Statement"))
                w.t(st, _iri(RDF + "subject"), _iri(node_iri(subj)))
                w.t(st, _iri(RDF + "predicate"), _iri(pred))
                w.t(st, _iri(RDF + "object"), _iri(node_iri(obj)))
                w.t(st, derived, row(d["source_file"], d["source_line"]))
                w.t(st, _iri(KM + "evidence"), _lit(d["evidence"]))
                if "justification" in d:
                    w.t(st, _iri(KM + "justification"), _lit(d["justification"]))
        return {"triples": w.n, "source_rows": len(rows_written), "file": str(path)}


# ------------------------------------------------------------------ SPARQL store
# SPARQL 存储
def open_store(path: Path = NT_EXPORT, with_ontology: bool = True):
    """In-memory Oxigraph store with the exported graph (and the ontology) loaded. / 在内存 Oxigraph 存储中载入图谱及本体。"""
    # Why Oxigraph in memory: a full SPARQL 1.1 engine as a Python package, no server to install.
    # Loading the 3 million triples takes ~20 s; the web app does it once and keeps the store.
    # 为什么用内存版 Oxigraph：它是完整的 SPARQL 1.1 引擎，以 Python 包形式提供，无需安装服务器。
    # 载入 300 万个三元组约需 20 秒；网页只载入一次并常驻内存。
    import pyoxigraph as ox
    if not path.exists():
        raise FileNotFoundError(f"{path} not found - run `python export_rdf.py` first")
    store = ox.Store()
    with gzip.open(path, "rb") as fh:
        store.bulk_load(fh, ox.RdfFormat.N_TRIPLES)
    if with_ontology:
        store.bulk_load(path=str(ONTOLOGY), format=ox.RdfFormat.TURTLE)
    return store


def term_value(term):
    """Python value of an Oxigraph term (IRI -> str, typed literal -> int/float/bool/str). / 将 Oxigraph 的 IRI 和类型化字面量转换为 Python 值。"""
    import pyoxigraph as ox
    if term is None:
        return None
    if isinstance(term, ox.NamedNode):
        return term.value
    if isinstance(term, ox.Literal):
        dt = term.datatype.value if term.datatype else ""
        if dt.endswith(("#integer", "#nonNegativeInteger", "#positiveInteger")):
            return int(term.value)
        if dt.endswith("#double"):
            return float(term.value)
        if dt.endswith("#boolean"):
            return term.value == "true"
        return term.value
    return str(term)


def sparql_literal(value) -> str:
    """Python value -> SPARQL term for a VALUES row. / 将 Python 值编码为 VALUES 可用的 SPARQL 项。"""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, tuple):                      # (lexical form, xsd datatype local name) / 保存字面形式与 XSD 数据类型的本地名称。
        return f'"{value[0]}"^^xsd:{value[1]}'
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def load_query(name: str, **params) -> str:
    """Text of rdf/queries/<name>.rq. Each file is a complete, runnable SPARQL query whose
    example parameters are one VALUES line marked '# parameters'; keyword arguments replace
    the values on that line (in the order of its variables).

    每个查询文件可独立运行。关键字参数按变量顺序替换带参数标记的 VALUES 行。
    """
    # Why a VALUES line instead of string formatting inside the query: the .rq files stay valid,
    # runnable SPARQL that can be pasted into any SPARQL tool, and every parameter is encoded by
    # sparql_literal (quotes escaped, datatypes explicit), which avoids SPARQL injection.
    # Example: load_query("q3", event_id=..., before=60, after=30) rewrites
    #   VALUES (?event_id ?before ?after) { (...) }  # parameters
    # 为什么用 VALUES 行而不是在查询文本里拼字符串：.rq 文件始终是可以直接粘贴到任何 SPARQL
    # 工具里运行的合法查询；每个参数都经 sparql_literal 编码（转义引号、显式数据类型），避免注入。
    # 例如 load_query("q3", event_id=..., before=60, after=30) 会改写上面那一行。
    text = (QUERY_DIR / f"{name}.rq").read_text(encoding="utf-8")
    if not params:
        return text
    out = []
    for line in text.splitlines():
        if line.rstrip().endswith("# parameters"):
            head = line[:line.index("{")]
            names = [t.lstrip("?") for t in head.replace("VALUES", "").replace("(", " ").replace(")", " ").split()]
            if set(params) != set(names):
                raise ValueError(f"{name}.rq expects parameters {names}, got {sorted(params)}")
            row = " ".join(sparql_literal(params[n]) for n in names)
            line = f"{head}{{ ({row}) }}  # parameters"
        out.append(line)
    return "\n".join(out)


def select(store, query: str) -> list[dict]:
    """Run a SELECT query and return rows as dicts of Python values. / 执行 SELECT 并将结果行转为 Python 字典。"""
    # Queries typed without PREFIX lines (e.g. in the web console) get the standard prefixes.
    # 没写 PREFIX 的查询（例如网页控制台中输入的）会自动加上标准前缀。
    if "PREFIX" not in query:
        query = SPARQL_PREFIXES + query
    res = store.query(query)
    names = [v.value for v in res.variables]
    return [{n: term_value(sol[n]) for n in names} for sol in res]

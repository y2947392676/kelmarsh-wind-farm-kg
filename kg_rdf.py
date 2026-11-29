"""RDF version of the Task 1 graph: namespaces, IRIs, export to N-Triples and the SPARQL store.

The NetworkX graph (build.py) stays the build format. This module writes the same nodes,
relationships and properties as RDF that reuses W3C vocabularies (SOSA/SSN, PROV-O, SKOS),
see rdf/ontology.ttl. Nothing is added or dropped: export_rdf.py --verify rebuilds the
NetworkX graph from the RDF file and compares it with the original.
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
KM = BASE + "ontology#"          # classes and properties
KD = BASE + "id/"                # data (one IRI per node, source row and reified link)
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
_ID_KIND = {"turbine": "turbine", "signal": "signal", "component": "component",
            "code": "code", "event": "event", "obs": "obs"}


def node_iri(nid: str) -> str:
    """'obs:Kelmarsh_6:2021-02-05T08:30:00:power' -> <.../id/obs/Kelmarsh_6:2021-02-05T08:30:00:power>."""
    kind, rest = nid.split(":", 1)
    return f"{KD}{_ID_KIND[kind]}/{quote(rest, safe=':-_.~')}"


def iri_to_node_id(iri: str) -> str:
    kind, rest = iri[len(KD):].split("/", 1)
    return f"{kind}:{unquote(rest)}"


def row_iri(source_file: str, source_line: int) -> str:
    return f"{KD}row/{quote(source_file, safe='-_.~')}/L{int(source_line)}"


def link_iri(rel: str, u: str, v: str) -> str:
    return f"{KD}link/{rel.lower()}/{quote(u, safe=':-_.~')}/{quote(v, safe=':-_.~')}"


def to_xsd_datetime(text: str) -> str:
    """Greenbyte 'YYYY-MM-DD hh:mm:ss' (file header: Time zone: UTC) -> xsd:dateTime in UTC."""
    return text.replace(" ", "T") + "Z"


def from_xsd_datetime(text: str) -> str:
    return text.rstrip("Z").replace("T", " ")


# ------------------------------------------------------------------ N-Triples writing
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
EDGE_MAP = {
    "HAS_OBSERVATION": (SOSA + "hasFeatureOfInterest", True, "target"),
    "OF_SIGNAL": (SOSA + "observedProperty", False, "source"),
    "HAS_EVENT": (KM + "hasEvent", False, "target"),
    "HAS_CODE": (KM + "hasCode", False, "source"),
    "MEASURES_ON": (KM + "measuresOn", False, None),      # reified with its own source row
}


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
    relationship source row does not follow the mapping above (nothing is silently dropped)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rows_written: set[str] = set()
    a = _iri(RDF + "type")
    derived = _iri(PROV + "wasDerivedFrom")
    ident = _iri(DCT + "identifier")
    # sorted output, no file name and mtime=0 in the gzip header: the same graph always gives
    # a byte-identical file
    with open(path, "wb") as out, \
            gzip.GzipFile(filename="", mode="wb", fileobj=out, compresslevel=6, mtime=0) as raw, \
            io.TextIOWrapper(raw, encoding="utf-8", newline="\n") as fh:
        w = _Writer(fh)

        def row(source_file, source_line):
            r = row_iri(source_file, source_line)
            if r not in rows_written:
                rows_written.add(r)
                w.t(_iri(r), a, _iri(KM + "SourceRow"))
                w.t(_iri(r), _iri(KM + "sourceFile"), _lit(source_file))
                w.t(_iri(r), _iri(KM + "sourceLine"), _lit(int(source_line), "positiveInteger"))
            return _iri(r)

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
def open_store(path: Path = NT_EXPORT, with_ontology: bool = True):
    """In-memory Oxigraph store with the exported graph (and the ontology) loaded."""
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
    """Python value of an Oxigraph term (IRI -> str, typed literal -> int/float/bool/str)."""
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
    """Python value -> SPARQL term for a VALUES row."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, tuple):                      # (lexical form, xsd datatype local name)
        return f'"{value[0]}"^^xsd:{value[1]}'
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def load_query(name: str, **params) -> str:
    """Text of rdf/queries/<name>.rq. Each file is a complete, runnable SPARQL query whose
    example parameters are one VALUES line marked '# parameters'; keyword arguments replace
    the values on that line (in the order of its variables)."""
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
    """Run a SELECT query and return rows as dicts of Python values."""
    if "PREFIX" not in query:
        query = SPARQL_PREFIXES + query
    res = store.query(query)
    names = [v.value for v in res.variables]
    return [{n: term_value(sol[n]) for n in names} for sol in res]

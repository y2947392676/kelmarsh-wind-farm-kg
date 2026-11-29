"""Export the Task 1 graph as RDF (gzip N-Triples) and check that nothing was lost.

Usage:  python export_rdf.py            write output/rdf/kelmarsh_task1.nt.gz and output/rdf/sample.ttl
        python export_rdf.py --verify   also parse the RDF file again, rebuild the NetworkX graph
                                        from it and compare every node, relationship and property
Input:  the saved graph (output/graph_task1.pkl, or the committed nodes/edges export).
"""
from __future__ import annotations

import argparse
import gzip
import json
import time
from collections import defaultdict

from kg_common import OUT_DIR, load_graph
from kg_rdf import (DCT, EDGE_MAP, KD, KM, NODE_PROPS, NT_EXPORT, ONTOLOGY, PREFIXES, PROV, RDF,
                    RDF_OUT, from_xsd_datetime, iri_to_node_id, node_iri, write_ntriples)


def graph_from_rdf(path=NT_EXPORT):
    """Parse the N-Triples file with Oxigraph's parser and rebuild a NetworkX MultiDiGraph."""
    import networkx as nx
    import pyoxigraph as ox
    by_subject = defaultdict(list)
    with gzip.open(path, "rb") as fh:
        for t in ox.parse(fh, ox.RdfFormat.N_TRIPLES):
            by_subject[t.subject.value].append((t.predicate.value, t.object))

    def value(o):
        dt = o.datatype.value if isinstance(o, ox.Literal) and o.datatype else ""
        if dt.endswith("#dateTime"):
            return from_xsd_datetime(o.value)
        if dt.endswith(("#integer", "#nonNegativeInteger", "#positiveInteger")):
            return int(o.value)
        if dt.endswith("#double"):
            return float(o.value)
        if dt.endswith("#boolean"):
            return o.value == "true"
        return o.value

    rows = {}
    for s, po in by_subject.items():
        if (RDF + "type", ox.NamedNode(KM + "SourceRow")) in po:
            d = {p: o for p, o in po}
            rows[s] = (d[KM + "sourceFile"].value, int(d[KM + "sourceLine"].value))
    pred_to_prop = {nt: {pred: prop for prop, (pred, _) in props.items()} for nt, props in NODE_PROPS.items()}
    pred_to_edge = {pred: (rel, rev) for rel, (pred, rev, _) in EDGE_MAP.items()}

    G = nx.MultiDiGraph()
    pending_edges = []
    for s, po in by_subject.items():
        if not s.startswith(KD) or s.startswith(KD + "row/") or s.startswith(KD + "link/"):
            continue
        d = defaultdict(list)
        for p, o in po:
            d[p].append(o)
        ntype = d[RDF + "type"][0].value[len(KM):]
        nid = d[DCT + "identifier"][0].value
        assert iri_to_node_id(s) == nid, (s, nid)
        src = rows[d[PROV + "wasDerivedFrom"][0].value]
        attrs = {"type": ntype, "source_file": src[0], "source_line": src[1]}
        for p, objs in d.items():
            if p in pred_to_prop[ntype]:
                attrs[pred_to_prop[ntype][p]] = value(objs[0])
            elif p in pred_to_edge:
                for o in objs:
                    pending_edges.append((nid, p, iri_to_node_id(o.value)))
        G.add_node(nid, **attrs)
    for subj, p, obj in pending_edges:
        rel, reverse = pred_to_edge[p]
        u, v = (obj, subj) if reverse else (subj, obj)
        shares = EDGE_MAP[rel][2]
        if shares is not None:
            owner = G.nodes[v if shares == "target" else u]
            G.add_edge(u, v, key=rel, type=rel, source_file=owner["source_file"],
                       source_line=owner["source_line"], evidence="csv_field")
    for s, po in by_subject.items():
        if s.startswith(KD + "link/"):
            d = {p: o for p, o in po}
            pred = d[RDF + "predicate"].value
            rel, reverse = pred_to_edge[pred]
            subj, obj = iri_to_node_id(d[RDF + "subject"].value), iri_to_node_id(d[RDF + "object"].value)
            u, v = (obj, subj) if reverse else (subj, obj)
            src = rows[d[PROV + "wasDerivedFrom"].value]
            attrs = {"type": rel, "source_file": src[0], "source_line": src[1],
                     "evidence": d[KM + "evidence"].value}
            if KM + "justification" in d:
                attrs["justification"] = d[KM + "justification"].value
            G.add_edge(u, v, key=rel, **attrs)
    return G


def compare(G, H) -> list[str]:
    """Differences between two graphs (empty list = identical nodes, edges and properties)."""
    diffs = []
    if set(G.nodes) != set(H.nodes):
        diffs.append(f"node sets differ: {len(set(G.nodes) ^ set(H.nodes))} ids")
    for n in set(G.nodes) & set(H.nodes):
        if dict(G.nodes[n]) != dict(H.nodes[n]):
            diffs.append(f"node {n}: {dict(G.nodes[n])} != {dict(H.nodes[n])}")
    ge = {(u, v, k): d for u, v, k, d in G.edges(keys=True, data=True)}
    he = {(u, v, k): d for u, v, k, d in H.edges(keys=True, data=True)}
    if set(ge) != set(he):
        diffs.append(f"edge sets differ: {len(set(ge) ^ set(he))} edges")
    for e in set(ge) & set(he):
        if ge[e] != he[e]:
            diffs.append(f"edge {e}: {ge[e]} != {he[e]}")
    return diffs[:20]


def write_sample(G):
    """Readable Turtle extract for the report and the defense: all nodes except observations,
    plus the 13 observations of SCADA row 5102 of Kelmarsh 6 (proposal fact 3)."""
    import rdflib
    keep = {n for n, d in G.nodes(data=True) if d["type"] != "Observation"}
    keep |= {n for n, d in G.nodes(data=True) if d["type"] == "Observation"
             and d["source_line"] == 5102 and n.startswith("obs:Kelmarsh_6:")}
    keep_iris = {node_iri(n) for n in keep}
    g = rdflib.Graph()
    for p, ns in PREFIXES.items():
        g.bind(p, ns)
    with gzip.open(NT_EXPORT, "rt", encoding="utf-8") as fh:
        lines = [ln for ln in fh if ln.split(" ", 1)[0][1:-1] in keep_iris
                 or ln.startswith(f"<{KD}link/")]
    g.parse(data="".join(lines), format="nt")
    rows = {o for o in g.objects(None, rdflib.URIRef(PROV + "wasDerivedFrom"))}
    with gzip.open(NT_EXPORT, "rt", encoding="utf-8") as fh:
        row_lines = [ln for ln in fh if ln.startswith(f"<{KD}row/")
                     and rdflib.URIRef(ln.split(" ", 1)[0][1:-1]) in rows]
    g.parse(data="".join(row_lines), format="nt")
    out = RDF_OUT / "sample.ttl"
    header = ("# Extract of output/rdf/kelmarsh_task1.nt.gz (generated by export_rdf.py): every node except\n"
              "# the 413,879 observations, plus the 13 observations of Kelmarsh 6 SCADA line 5102.\n")
    out.write_text(header + g.serialize(format="turtle"), encoding="utf-8")
    return out, len(g)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    t0 = time.time()
    G = load_graph()
    info = write_ntriples(G)
    sample, n_sample = write_sample(G)
    info.update({"nodes": G.number_of_nodes(), "edges": G.number_of_edges(),
                 "sample_ttl": sample.relative_to(OUT_DIR.parent).as_posix(), "sample_triples": n_sample,
                 "ontology": ONTOLOGY.relative_to(OUT_DIR.parent).as_posix()})
    info["file"] = NT_EXPORT.relative_to(OUT_DIR.parent).as_posix()
    print(f"Wrote {info['file']}: {info['triples']:,} triples, {info['source_rows']:,} source rows "
          f"({time.time() - t0:.0f} s)")
    if a.verify:
        H = graph_from_rdf()
        diffs = compare(G, H)
        info["round_trip_identical"] = not diffs
        print("Round trip RDF -> graph:", "identical (all nodes, edges and properties)" if not diffs
              else "DIFFERENT:\n  " + "\n  ".join(diffs))
    (RDF_OUT / "export_summary.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    if a.verify and not info["round_trip_identical"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

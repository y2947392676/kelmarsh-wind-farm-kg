"""Task 1 questions Q1-Q3 as SPARQL queries over the RDF version of the graph.

Usage:  python sparql_queries.py                 run the planned examples, save results, cross-check
        python sparql_queries.py q2 --code 1700  one query with other parameters
Input:  output/rdf/kelmarsh_task1.nt.gz (written by export_rdf.py; created here if missing)
        rdf/queries/*.rq (complete SPARQL queries; they also run in any SPARQL 1.1 tool)
Output: output/results/sparql/*.csv, output/results/sparql/results.md

Cross-check: every SPARQL answer is compared with the answer of the NetworkX queries in
queries.py on the same graph (same rows, same values, same source lines).
"""
from __future__ import annotations

import argparse
import math
import time

import pandas as pd

from kg_common import OUT_DIR, load_graph
from kg_rdf import NT_EXPORT, from_xsd_datetime, load_query, open_store, select

RES_DIR = OUT_DIR / "results" / "sparql"


def _dt(s: str):
    return (s.replace(" ", "T") + "Z", "dateTime")


def sq1(store, turbine=6, day="2021-02-05", component="gearbox"):
    q = load_query("q1", turbineId=f"turbine:Kelmarsh_{turbine}", day=day,
                   componentId=f"component:{component}")
    df = pd.DataFrame(select(store, q))
    if len(df):
        df["time"] = df["time"].map(from_xsd_datetime)
    return df, q


def sq2(store, code=1050):
    q = load_query("q2", code=code)
    df = pd.DataFrame(select(store, q))
    if len(df):
        for c in ("start", "end"):
            df[c] = df[c].map(from_xsd_datetime)
    counts = select(store, load_query("q2_counts", code=code))
    return df, q, counts


def events_at(store, turbine: int, event_start: str) -> list[dict]:
    """Alarms of a turbine that start at event_start ('YYYY-MM-DD hh:mm:ss'), by source line."""
    return select(store, load_query("q3_events", turbineId=f"turbine:Kelmarsh_{turbine}",
                                    eventStart=_dt(event_start)))


def sq3(store, turbine=6, event_start="2021-02-05 08:33:07", before_min=60, after_min=30, event_id=None):
    """Q3 for one alarm. The alarm is given by its event id; if only turbine and start time are
    given, the first alarm with that start (lowest source line, as in queries.py) is used."""
    if event_id is None:
        at = events_at(store, turbine, event_start)
        if not at:
            empty = pd.DataFrame()
            return empty, "", empty
        event_id = at[0]["event_id"]
    q = load_query("q3", event_id=event_id,
                   before=(f"PT{before_min}M", "dayTimeDuration"), after=(f"PT{after_min}M", "dayTimeDuration"))
    long = pd.DataFrame(select(store, q))
    if not len(long):
        return long, q, long
    long["time"] = long["time"].map(from_xsd_datetime)
    long["signal"] = long["signal"] + " (" + long["unit"] + ")"
    wide = long.pivot(index="time", columns="signal", values="value").sort_index()
    wide.insert(0, "scada_source_line", long.groupby("time").source_line.first())
    return wide.reset_index(), q, long


def _same(a: pd.DataFrame, b: pd.DataFrame, keys: list[str]) -> str | None:
    """None if both tables hold the same rows (order ignored), else a short reason."""
    if len(a) != len(b):
        return f"{len(a)} rows vs {len(b)} rows"
    if set(a.columns) != set(b.columns):
        return f"columns differ: {sorted(set(a.columns) ^ set(b.columns))}"
    a = a.sort_values(keys).reset_index(drop=True)
    b = b[a.columns].sort_values(keys).reset_index(drop=True)
    for c in a.columns:
        for x, y in zip(a[c], b[c]):
            if isinstance(x, float) and isinstance(y, float):
                if not (x == y or (math.isnan(x) and math.isnan(y))):
                    return f"column {c}: {x} vs {y}"
            elif str(x) != str(y):
                return f"column {c}: {x!r} vs {y!r}"
    return None


def cross_check(G, store) -> list[tuple[str, str]]:
    """Run each planned example with both implementations and compare."""
    import queries as nxq
    out = []
    for name, sparql_fn, nx_fn, kwargs, keys in [
        ("Q1 gearbox, Kelmarsh 6, 2021-02-05", sq1, nxq.q1, {}, ["signal", "time"]),
        ("Q1 generator bearing, Kelmarsh 1, 2021-01-02", sq1, nxq.q1,
         {"turbine": 1, "day": "2021-01-02", "component": "generator_bearing"}, ["signal", "time"]),
        ("Q2 code 1050", sq2, nxq.q2, {}, ["event_id"]),
        ("Q2 code 1700", sq2, nxq.q2, {"code": 1700}, ["event_id"]),
        ("Q3 Kelmarsh 6, 2021-02-05 08:33:07", sq3, nxq.q3, {}, ["time"]),
        ("Q3 Kelmarsh 6, 2021-02-05 08:40:36 (two alarms in the same second)", sq3, nxq.q3,
         {"event_start": "2021-02-05 08:40:36"}, ["time"]),
    ]:
        s_df = sparql_fn(store, **kwargs)[0]
        n_df = nx_fn(G, **kwargs)[0]
        why = _same(s_df, n_df, keys)
        out.append((name, "identical" if why is None else f"DIFFERENT: {why}", len(s_df)))
    return out


def run_all():
    t0 = time.time()
    if not NT_EXPORT.exists():
        import export_rdf
        export_rdf.write_ntriples(load_graph())
    store = open_store()
    load_s = time.time() - t0
    RES_DIR.mkdir(parents=True, exist_ok=True)
    md = ["# Task 1 query results (SPARQL)", "",
          f"RDF graph: `output/rdf/kelmarsh_task1.nt.gz` + `rdf/ontology.ttl`, {len(store):,} triples, "
          f"loaded into an in-memory Oxigraph store in {load_s:.0f} s.", ""]

    df, q = sq1(store)
    df.to_csv(RES_DIR / "q1_gearbox_kelmarsh6_2021-02-05.csv", index=False, encoding="utf-8-sig")
    md += ["## Q1. Which gearbox measurements are available for Kelmarsh 6 on 2021-02-05?", "",
           "Query: `rdf/queries/q1.rq`", "", f"{len(df)} values of {df['signal'].nunique()} signals.", "",
           df.head(8).to_markdown(index=False), ""]

    for code in (1050, 1700):
        df, q, counts = sq2(store, code)
        df.to_csv(RES_DIR / f"q2_code{code}.csv", index=False, encoding="utf-8-sig")
        md += [f"## Q2. When did the turbines report alarm code {code}?", "",
               "Query: `rdf/queries/q2.rq` (summary: `rdf/queries/q2_counts.rq`)", "",
               "Events per turbine: " + ", ".join(f"{c['turbine']}: {c['events']}" for c in counts), "",
               df.to_markdown(index=False), ""]

    wide, q, long = sq3(store)
    wide.to_csv(RES_DIR / "q3_kelmarsh6_2021-02-05_0833.csv", index=False, encoding="utf-8-sig")
    ev = long.iloc[0]
    md += ["## Q3. What did the sensors record near the Kelmarsh 6 alarm at 2021-02-05 08:33:07?", "",
           "Query: `rdf/queries/q3.rq`", "",
           f"Event {ev['event_id']} ({ev['status']}, code {ev['code']} '{ev['message']}', status line "
           f"{ev['event_line']}). {len(wide)} SCADA timestamps x {wide.shape[1] - 2} signals. "
           "Time association only, not a cause.", "",
           wide.to_markdown(index=False), ""]

    print("Cross-check against the NetworkX queries (queries.py) ...")
    G = load_graph()
    checks = cross_check(G, store)
    md += ["## Cross-check: SPARQL vs NetworkX queries", "",
           "| Example | Rows | Result |", "|---|---|---|"]
    md += [f"| {n} | {rows} | {r} |" for n, r, rows in checks]
    md.append("")
    (RES_DIR / "results.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(f"  {n}: {r} ({rows} rows)" for n, r, rows in checks))
    print(f"Saved output/results/sparql/ ({time.time() - t0:.0f} s)")
    if any(not r.startswith("identical") for _, r, _ in checks):
        raise SystemExit(1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("query", nargs="?", choices=["q1", "q2", "q3"])
    ap.add_argument("--turbine", type=int, default=6)
    ap.add_argument("--day", default="2021-02-05")
    ap.add_argument("--component", default="gearbox")
    ap.add_argument("--code", type=int, default=1050)
    ap.add_argument("--event-start", default="2021-02-05 08:33:07")
    ap.add_argument("--event-id", help="choose the alarm by id, e.g. event:Kelmarsh_6:L864 (q3)")
    ap.add_argument("--show-query", action="store_true", help="print the SPARQL text that was run")
    a = ap.parse_args()
    if a.query is None:
        run_all()
    else:
        st = open_store()
        if a.query == "q1":
            df, q = sq1(st, a.turbine, a.day, a.component)
        elif a.query == "q2":
            df, q, counts = sq2(st, a.code)
            print("Events per turbine:", {c["turbine"]: c["events"] for c in counts})
        else:
            df, q, _ = sq3(st, a.turbine, a.event_start, event_id=a.event_id)
            if a.event_id is None:
                same = events_at(st, a.turbine, a.event_start)
                if len(same) > 1:
                    print("Alarms starting in this second:", ", ".join(f"{e['event_id']} ({e['code']})" for e in same),
                          "- the first is shown; use --event-id for another.")
        if a.show_query:
            print(q)
        print(df.to_string(index=False) if len(df) else "No rows.")

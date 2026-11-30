"""Task 1 questions Q1-Q3 as SPARQL queries over the RDF version of the graph.

Usage:  python sparql_queries.py                 run the planned examples, save results, cross-check
        python sparql_queries.py q2 --code 1700  one query with other parameters
Input:  output/rdf/kelmarsh_task1.nt.gz (written by export_rdf.py; created here if missing)
        rdf/queries/*.rq (complete SPARQL queries; they also run in any SPARQL 1.1 tool)
Output: output/results/sparql/*.csv, output/results/sparql/results.md

Cross-check: every SPARQL answer is compared with the answer of the NetworkX queries in
queries.py on the same graph (same rows, same values, same source lines).

在 RDF 图上执行 Q1 至 Q3。支持带参数的单独查询，也可运行预设示例、保存结果并交叉核对。

Flow of one query: load_query fills the VALUES line of rdf/queries/<q>.rq -> select runs it in the
Oxigraph store -> rows become a DataFrame -> xsd:dateTime values are turned back into the
Greenbyte text "YYYY-MM-DD hh:mm:ss" so the table matches queries.py and the CSV exactly.
一次查询的流程：load_query 填好 rdf/queries/<q>.rq 中的 VALUES 行 -> select 在 Oxigraph 中执行
-> 结果行转为 DataFrame -> xsd:dateTime 再转回 Greenbyte 文本 "YYYY-MM-DD hh:mm:ss"，
使表格与 queries.py 和原始 CSV 完全一致。
"""
from __future__ import annotations

import argparse
import math
import time

import pandas as pd

from kg_common import OUT_DIR, load_graph
from kg_rdf import NT_EXPORT, from_xsd_datetime, load_query, open_store, select

RES_DIR = OUT_DIR / "results" / "sparql"


# _dt: Greenbyte text -> (lexical form, datatype) tuple; sparql_literal turns it into
# "2021-02-05T08:33:07Z"^^xsd:dateTime. The "Z" says UTC, as in the file header.
# _dt：Greenbyte 文本 -> (字面形式, 数据类型) 元组；sparql_literal 再把它变成
# "2021-02-05T08:33:07Z"^^xsd:dateTime。“Z”表示 UTC，与文件头一致。
def _dt(s: str):
    return (s.replace(" ", "T") + "Z", "dateTime")


# sq1/sq2/sq3 return the result table and the exact SPARQL text that was run (the web app shows
# that text next to the result, so the answer can be reproduced in any SPARQL tool).
# sq1/sq2/sq3 返回结果表以及实际执行的 SPARQL 文本（网页会把文本显示在结果旁边，
# 任何 SPARQL 工具都能复现这个答案）。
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
    # A second, small query gives the count per turbine including turbines with 0 events
    # (an OPTIONAL + COUNT in q2_counts.rq), which the row list alone cannot show.
    # 第二个小查询给出每台风机的次数，包括 0 次的风机（q2_counts.rq 中用 OPTIONAL + COUNT），
    # 只看结果行是看不出 0 次的。
    counts = select(store, load_query("q2_counts", code=code))
    return df, q, counts


def events_at(store, turbine: int, event_start: str) -> list[dict]:
    """Alarms of a turbine that start at event_start ('YYYY-MM-DD hh:mm:ss'), by source line. / 按来源行号列出指定风机在给定开始时间启动的告警。"""
    return select(store, load_query("q3_events", turbineId=f"turbine:Kelmarsh_{turbine}",
                                    eventStart=_dt(event_start)))


def sq3(store, turbine=6, event_start="2021-02-05 08:33:07", before_min=60, after_min=30, event_id=None):
    """Q3 for one alarm. The alarm is given by its event id; if only turbine and start time are
    given, the first alarm with that start (lowest source line, as in queries.py) is used.

    对单个告警运行 Q3。优先按事件 ID 匹配；只给风机和开始时间时取来源行号最小的告警。
    """
    # Without an id, resolve turbine + start time to an id first (q3_events.rq, ordered by source
    # line), so the main query q3.rq always works on exactly one alarm. If nothing starts at that
    # time, empty tables and an empty query text are returned.
    # 没有给 ID 时，先用 q3_events.rq 把 风机 + 开始时间 解析成 ID（按来源行排序），保证主查询
    # q3.rq 始终只针对一条告警。该时刻没有告警时返回空表和空查询文本。
    if event_id is None:
        at = events_at(store, turbine, event_start)
        if not at:
            empty = pd.DataFrame()
            return empty, "", empty
        event_id = at[0]["event_id"]
    # Window sizes are passed as xsd:dayTimeDuration ("PT60M") so the FILTER in q3.rq can do
    # real date arithmetic (?eventStart - ?before) instead of comparing strings.
    # 时间窗以 xsd:dayTimeDuration（"PT60M"）传入，q3.rq 中的 FILTER 可以做真正的时间运算
    # （?eventStart - ?before），而不是比较字符串。
    q = load_query("q3", event_id=event_id,
                   before=(f"PT{before_min}M", "dayTimeDuration"), after=(f"PT{after_min}M", "dayTimeDuration"))
    long = pd.DataFrame(select(store, q))
    if not len(long):
        return long, q, long
    # Same reshaping as queries.q3: long (one row per value) -> wide (one column per signal), with
    # the SCADA line per timestamp in front. The long table is returned too (it has the event
    # fields used for the note).
    # 与 queries.q3 相同的变形：长表（每个值一行）-> 宽表（每个信号一列），前面加上每个时刻的
    # SCADA 行号。同时返回长表（其中含有用于说明文字的事件字段）。
    long["time"] = long["time"].map(from_xsd_datetime)
    long["signal"] = long["signal"] + " (" + long["unit"] + ")"
    wide = long.pivot(index="time", columns="signal", values="value").sort_index()
    wide.insert(0, "scada_source_line", long.groupby("time").source_line.first())
    return wide.reset_index(), q, long


def window_events(store, event_id="event:Kelmarsh_6:L842", before_min=60, after_min=30):
    """Alarms of the same turbine that overlap the Q3 window of event_id (q3_window_events.rq),
    ordered by start time and Status line. Returns (table, SPARQL text).

    与 event_id 的 Q3 时间窗重叠的同一风机告警，按开始时间和 Status 行号排序；返回（结果表, SPARQL 文本）。
    """
    q = load_query("q3_window_events", selected=event_id,
                   before=(f"PT{before_min}M", "dayTimeDuration"), after=(f"PT{after_min}M", "dayTimeDuration"))
    df = pd.DataFrame(select(store, q))
    if len(df):
        for c in ("start", "end"):
            df[c] = df[c].map(from_xsd_datetime)
    return df, q


def _same(a: pd.DataFrame, b: pd.DataFrame, keys: list[str]) -> str | None:
    """None if both tables hold the same rows (order ignored), else a short reason. / 忽略行顺序后两表内容相同则返回 None，否则返回简短的差异原因。"""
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
    """Run each planned example with both implementations and compare. / 用两套实现运行预设示例并比较结果。"""
    # Two independent implementations (graph traversal in Python, SPARQL over RDF) must give the
    # same rows, values and source lines; this is the evidence that the RDF export lost nothing
    # and that the SPARQL queries mean the same as the original ones. The examples include the
    # same-second case (08:40:36) to prove the event-id selection agrees.
    # 两套独立实现（Python 图遍历、RDF 上的 SPARQL）必须给出相同的行、数值和来源行；这证明 RDF
    # 导出没有丢失信息，SPARQL 查询与原查询含义相同。示例包含同一秒告警（08:40:36），
    # 以验证按事件 ID 选择的结果一致。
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
        ("Q3 window alarms of event:Kelmarsh_6:L842", window_events, nxq.window_events, {}, ["event_id"]),
        ("Q3 window alarms of event:Kelmarsh_6:L864 (same second as L863)", window_events, nxq.window_events,
         {"event_id": "event:Kelmarsh_6:L864"}, ["event_id"]),
    ]:
        s_df = sparql_fn(store, **kwargs)[0]
        n_df = nx_fn(G, **kwargs)[0]
        why = _same(s_df, n_df, keys)
        out.append((name, "identical" if why is None else f"DIFFERENT: {why}", len(s_df)))
    return out


# run_all: export the RDF if needed, run the planned examples, save CSV + results.md, run the
# cross-check, and exit with code 1 if any example differs (so a script or CI notices).
# run_all：必要时先导出 RDF，运行预设示例，保存 CSV 和 results.md，再做交叉核对；任何示例不一致
# 都以退出码 1 结束（脚本或 CI 能发现）。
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

    wev, q = window_events(store, ev["event_id"])
    wev.to_csv(RES_DIR / "q3_window_events_kelmarsh6_L842.csv", index=False, encoding="utf-8-sig")
    md += ["### Q3 window alarms: which alarms of Kelmarsh 6 overlap the same window?", "",
           "Query: `rdf/queries/q3_window_events.rq`", "",
           f"{len(wev)} Stop/Warning alarms overlap the window ({int((wev.code == 1050).sum())} with code 1050). "
           "Ordered by start time, then Status line; alarms of the same second stay separate rows. "
           "Order and overlap in time only, not a cause.", "",
           wev[["event_id", "status", "start", "end", "code", "message", "source_line"]].to_markdown(index=False), ""]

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

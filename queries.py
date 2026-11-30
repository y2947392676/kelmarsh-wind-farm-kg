"""Task 1 queries Q1-Q3 over the saved graph.

Usage:  python queries.py                    (runs the planned examples)
        python queries.py q2 --code 1700     (single query with other parameters)
Output: output/results/q*.csv and output/results/results.md

对保存的图谱运行 Q1 至 Q3，可运行预设示例或按命令参数运行单个查询。

This is the NetworkX version of the three planned questions; sparql_queries.py answers the
same questions with SPARQL over the RDF export, and its cross_check compares both answers.
Each function returns (DataFrame, note): the rows plus one sentence that says how to read them,
including the special cases (unknown id, day not loaded, values missing in SCADA).
这是三个计划问题的 NetworkX 版本；sparql_queries.py 用 SPARQL 在 RDF 导出上回答同样的问题，
其中 cross_check 会比较两边的结果。每个函数返回 (DataFrame, 说明)：结果行，加一句说明如何
理解这些行，包括特殊情况（ID 不存在、该日未载入、SCADA 中数值缺失）。
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta

import pandas as pd

from kg_common import OUT_DIR, load_graph, scada_interval, turbine_id

RES_DIR = OUT_DIR / "results"
FMT = "%Y-%m-%d %H:%M:%S"


# interval_sentence(alarm start, {row stamp: SCADA line}) -> the sentence of the Q3 note that says
# which 10-minute row contains the alarm, under the interval-start assumption of
# data/dataset_meta.json (checked in check_report.md). The web app (store._q3_note) writes the same
# sentence. If that row is not in the window data (day not loaded, all values NaN), it says so.
# interval_sentence(告警开始时间, {行时间戳: SCADA 行号}) -> Q3 说明中的一句话：按 data/dataset_meta.json
# 的区间起点假设（在 check_report.md 中检验），告警落在哪个 10 分钟行。网页（store._q3_note）写出同一句话。
# 如果该行不在时间窗数据中（该日未载入或所有值为空），也会说明。
def interval_sentence(event_start: str, stamp_lines: dict) -> str:
    row, end = scada_interval(event_start)
    rule = ("Each 10-minute SCADA stamp is read as the start of its interval "
            "(an assumption inferred from the data, see data/dataset_meta.json)")
    if row in stamp_lines:
        return (f"{rule}: the alarm at {event_start[11:]} falls in the row stamped {row[11:]} "
                f"(SCADA line {int(stamp_lines[row])}), which covers [{row[11:]}, {end[11:]}) UTC.")
    return f"{rule}: the alarm falls in [{row[11:]}, {end[11:]}) UTC, but that row is not in the window data."


# Small traversal helpers. Edges use the relationship type as key, so filtering on k is how
# we follow one relationship type out of a node.
# 小的遍历函数。边以关系类型为 key，按 k 过滤就是沿某一种关系从节点出发。
def _events(G, tid):
    return [v for _, v, k in G.out_edges(tid, keys=True) if k == "HAS_EVENT"]


def _obs(G, tid):
    return (v for _, v, k in G.out_edges(tid, keys=True) if k == "HAS_OBSERVATION")


def _signal(G, oid):
    return next(v for _, v, k in G.out_edges(oid, keys=True) if k == "OF_SIGNAL")


# Cache: computing the loaded days scans all observations of a turbine once (~200k), so the
# result is kept per turbine for the life of the process.
# 缓存：计算已载入日期要扫描一台风机的全部观测（约 20 万个），因此每台风机只算一次。
_LOADED = {}


def loaded_days(G, tid):
    """Days for which SCADA rows of this turbine were imported (alarm days that start in 2021).
    Distinguishes 'not loaded' from 'loaded but NaN in SCADA'.

    查找该风机已导入的 2021 年告警日，区分未加载和 SCADA 数值缺失。
    """
    if tid not in _LOADED:
        _LOADED[tid] = {G.nodes[o]["time"][:10] for o in _obs(G, tid)}
    return _LOADED[tid]


def q1(G, turbine=6, day="2021-02-05", component="gearbox"):
    """Which <component> measurements are available for a turbine on an alarm day?
    Path: Component <-MEASURES_ON- Signal <-OF_SIGNAL- Observation <-HAS_OBSERVATION- Turbine.

    沿部件、信号、观测及风机查找指定告警日可用的部件测量值。
    """
    # Inputs: turbine number (1 or 6), day "YYYY-MM-DD", component name (e.g. "gearbox").
    # Output rows: one per (signal, 10-minute time) with value, unit and the SCADA source line.
    # The checks below run from the cheapest to the most specific, so the note says exactly
    # why a result is empty: unknown id -> component without signals -> day not loaded.
    # 输入：风机编号（1 或 6）、日期 "YYYY-MM-DD"、部件名（如 "gearbox"）。
    # 输出：每个（信号, 10 分钟时刻）一行，含数值、单位和 SCADA 来源行。
    # 下面的检查从最简单到最具体依次进行，结果为空时说明能准确指出原因：
    # ID 不存在 -> 部件没有关联信号 -> 该日未载入。
    tid, cid = turbine_id(turbine), f"component:{component}"
    if tid not in G or cid not in G:
        return pd.DataFrame(), f"Unknown turbine {tid} or component {cid}."
    signals = {u for u, _, k in G.in_edges(cid, keys=True) if k == "MEASURES_ON"}
    if not signals:
        return pd.DataFrame(), f"No selected signal is linked to {cid}; no measurements to return."
    if day not in loaded_days(G, tid):
        return pd.DataFrame(), (f"{day} was not loaded for {tid}: only days on which a Stop/Warning "
                                "event starts in 2021 are imported. This is not a missing value in SCADA.")
    rows = []
    for oid in _obs(G, tid):
        o = G.nodes[oid]
        if o["time"].startswith(day):
            sid = _signal(G, oid)
            if sid in signals:
                s = G.nodes[sid]
                rows.append({"turbine": G.nodes[tid]["name"], "time": o["time"], "signal": s["name"],
                             "value": o["value"], "unit": s["unit"], "component": component,
                             "source_file": o["source_file"], "source_line": o["source_line"]})
    df = pd.DataFrame(rows).sort_values(["signal", "time"]) if rows else pd.DataFrame()
    # 144 = ten-minute stamps in one day (24 x 6). The difference to the rows found are the
    # cells that are empty in SCADA on a loaded day (true missing values, not "not loaded").
    # 144 = 一天的 10 分钟时刻数（24 × 6）。与实际行数的差就是已载入日期中 SCADA 为空的单元格
    # （真正的缺失值，不是“未载入”）。
    expected = 144 * len(signals)
    note = (f"{len(signals)} signals linked to {cid} via MEASURES_ON (manual starter table); "
            f"{len(df)} of {expected} ten-minute values present, {expected - len(df)} missing (NaN in SCADA).")
    return df, note


def q2(G, code=1050):
    """When did each turbine report alarm code <code>?  Path: Turbine -HAS_EVENT-> Event -HAS_CODE-> EventCode. / 沿风机、事件和事件代码查询各风机何时报告指定代码。"""
    # Input: alarm code (int). Output: every Event with this code, one row each, sorted by
    # turbine and start time, with the Status file line as evidence. The note gives the count
    # per turbine and names turbines with no such event (a zero is an answer, not an error).
    # 输入：告警代码（整数）。输出：每条带此代码的事件一行，按风机和开始时间排序，附 Status
    # 文件行号作为证据。说明中给出每台风机的次数，并列出没有此代码的风机（0 次也是答案，不是错误）。
    cid = f"code:{code}"
    if cid not in G:
        return pd.DataFrame(), f"{cid} does not occur in the selected Stop/Warning records."
    rows = []
    for eid, _, k in G.in_edges(cid, keys=True):
        if k != "HAS_CODE":
            continue
        # walk back Event <-HAS_EVENT- Turbine to name the turbine
        # 沿 事件 <-HAS_EVENT- 风机 反向找到所属风机。
        tid = next(u for u, _, kk in G.in_edges(eid, keys=True) if kk == "HAS_EVENT")
        e = G.nodes[eid]
        rows.append({"turbine": G.nodes[tid]["name"], "event_id": eid, "status": e["status"],
                     "start": e["start"], "end": e["end"], "duration": e["duration"],
                     "code": code, "message": G.nodes[cid]["message"],
                     "source_file": e["source_file"], "source_line": e["source_line"]})
    df = pd.DataFrame(rows).sort_values(["turbine", "start"])
    counts = df.groupby("turbine").size().to_dict()
    missing = [G.nodes[t]["name"] for t in G if G.nodes[t]["type"] == "Turbine"
               and G.nodes[t]["name"] not in counts]
    note = f"Events per turbine: {counts}." + (f" No events for: {missing}." if missing else "")
    return df, note


def window_events(G, event_id="event:Kelmarsh_6:L842", before_min=60, after_min=30):
    """Q3 window alarms: the Stop/Warning events of the same turbine whose [start, end] overlaps the
    Q3 window of event_id. Same rule and columns as rdf/queries/q3_window_events.rq.

    Q3 窗口内告警：同一风机中 [开始, 结束] 与 event_id 的 Q3 时间窗重叠的 Stop/Warning 事件；
    规则和列与 rdf/queries/q3_window_events.rq 相同。
    """
    # Overlap, not "starts inside": an alarm that began before the window and was still active is
    # part of what the operator saw. Ordered by start, then Status line, so alarms of the same second
    # (L863, L864) stay separate rows in file order. Order only; no cause is implied.
    # 用“重叠”而不是“在窗口内开始”：窗口前开始、窗口内仍在持续的告警也是当时能看到的情况。按开始时间、
    # 再按 Status 行号排序，同一秒的告警（L863、L864）按文件顺序各占一行。只表示顺序，不表示因果。
    if event_id not in G or G.nodes[event_id]["type"] != "Event":
        return pd.DataFrame(), f"Unknown event {event_id}."
    tid = next(u for u, _, k in G.in_edges(event_id, keys=True) if k == "HAS_EVENT")
    t0 = datetime.strptime(G.nodes[event_id]["start"], FMT)
    lo, hi = (t0 - timedelta(minutes=before_min)).strftime(FMT), (t0 + timedelta(minutes=after_min)).strftime(FMT)
    rows = []
    for eid in _events(G, tid):
        e = G.nodes[eid]
        if e["start"] <= hi and e["end"] >= lo:
            cid = next(v for _, v, k in G.out_edges(eid, keys=True) if k == "HAS_CODE")
            rows.append({"event_id": eid, "status": e["status"], "start": e["start"], "end": e["end"],
                         "duration": e["duration"], "code": G.nodes[cid]["code"], "message": G.nodes[cid]["message"],
                         "source_file": e["source_file"], "source_line": e["source_line"]})
    df = pd.DataFrame(rows).sort_values(["start", "source_line"]).reset_index(drop=True)
    return df, f"{len(df)} Stop/Warning alarms of {tid} overlap the window {lo} to {hi} (order in time only, not a cause)."


def q3(G, turbine=6, event_start="2021-02-05 08:33:07", before_min=60, after_min=30, event_id=None):
    """What did the sensors record near a selected alarm?
    Path: Turbine -HAS_EVENT-> Event (time) ; Turbine -HAS_OBSERVATION-> Observation -OF_SIGNAL-> Signal.
    The alarm is given by event_id, or by turbine and start time; several alarms can start in the
    same second, then the first one (lowest source line) is used and the others are named.

    按事件 ID 或风机与开始时间定位告警，查询附近的观测；同一秒内的多个告警用事件 ID 区分。
    """
    # Inputs: either event_id (preferred, unique) or turbine + event_start "YYYY-MM-DD hh:mm:ss";
    # before_min / after_min = window size in minutes (defaults 60 and 30, as in the proposal).
    # Output: a wide table, one row per 10-minute SCADA stamp in [start - before, start + after],
    # one column per signal "<name> (<unit>)", plus scada_source_line (the CSV line of that row).
    # 输入：event_id（推荐，唯一）或 风机 + 开始时间 "YYYY-MM-DD hh:mm:ss"；before_min / after_min
    # 为时间窗分钟数（默认 60 和 30，与提案一致）。输出：宽表，[开始 - 前, 开始 + 后] 内每个
    # 10 分钟 SCADA 时刻一行，每个信号一列 "<名称> (<单位>)"，另有 scada_source_line（该行的 CSV 行号）。
    #
    # Why event_id: the start time alone can match several alarms (same second). With an id the
    # chosen alarm is put first and named in the note; the window is the same for all of them
    # because it only depends on the start time.
    # 为什么用 event_id：只凭开始时间可能匹配到同一秒的多条告警。给出 ID 时，选中的告警排在
    # 第一位并写进说明；时间窗只取决于开始时间，因此对同一秒的所有告警都相同。
    if event_id is not None:
        if event_id not in G or G.nodes[event_id]["type"] != "Event":
            return pd.DataFrame(), f"Unknown event {event_id}."
        tid = next(u for u, _, k in G.in_edges(event_id, keys=True) if k == "HAS_EVENT")
        turbine, event_start = int(tid.rsplit("_", 1)[1]), G.nodes[event_id]["start"]
    tid = turbine_id(turbine)
    ev = sorted((e for e in _events(G, tid) if G.nodes[e]["start"] == event_start),
                key=lambda e: G.nodes[e]["source_line"])
    if not ev:
        return pd.DataFrame(), f"No Stop/Warning event of {tid} starts at {event_start}."
    if event_id is not None:
        ev = [event_id] + [e for e in ev if e != event_id]
    # Window bounds as text: the stamps are "YYYY-MM-DD hh:mm:ss" strings, which sort in time
    # order, so a string comparison is a correct and fast time comparison. All times are UTC
    # (the Greenbyte header says "Time zone: UTC"). A window can cross midnight, so both days
    # are checked for "not loaded".
    # 时间窗边界用文本表示：时间戳是 "YYYY-MM-DD hh:mm:ss" 字符串，字典序就是时间顺序，
    # 字符串比较既正确又快。所有时间都是 UTC（Greenbyte 文件头注明 "Time zone: UTC"）。
    # 时间窗可能跨过午夜，所以两天都要检查是否未载入。
    t0 = datetime.strptime(event_start, FMT)
    lo, hi = (t0 - timedelta(minutes=before_min)).strftime(FMT), (t0 + timedelta(minutes=after_min)).strftime(FMT)
    window_days = sorted({lo[:10], hi[:10]})
    not_loaded = [d for d in window_days if d not in loaded_days(G, tid)]
    rows = []
    for oid in _obs(G, tid):
        o = G.nodes[oid]
        if lo <= o["time"] <= hi:
            s = G.nodes[_signal(G, oid)]
            rows.append({"time": o["time"], "signal": f"{s['name']} ({s['unit']})", "value": o["value"],
                         "source_line": o["source_line"]})
    # Empty window: tell apart "day not loaded" (by design) from "loaded but every value NaN".
    # 时间窗为空：区分“该日未载入”（按设计）和“已载入但所有值都为空”。
    if not rows:
        why = (f"day(s) {not_loaded} not loaded (only alarm days starting in 2021 are imported)"
               if not_loaded else "all values in the window are NaN in SCADA")
        return pd.DataFrame(), f"No observations of {tid} between {lo} and {hi}: {why}."
    # long (time, signal, value) -> wide (one column per signal). A missing value stays NaN in
    # its cell; every SCADA row has one source line, so the first line per time is that line.
    # 长表（时间, 信号, 数值）转为宽表（每个信号一列）。缺失值在对应单元格中保持 NaN；
    # 同一时刻的所有值来自同一 SCADA 行，所以取每个时刻的第一个行号即可。
    long = pd.DataFrame(rows)
    wide = long.pivot(index="time", columns="signal", values="value").sort_index()
    lines = long.groupby("time").source_line.first()
    wide.insert(0, "scada_source_line", lines)
    e = G.nodes[ev[0]]
    code = next(v for _, v, k in G.out_edges(ev[0], keys=True) if k == "HAS_CODE")
    note = (f"Event {ev[0]} ({e['status']}, {G.nodes[code]['code']} '{G.nodes[code]['message']}', "
            f"status line {e['source_line']}). Window {lo} to {hi}; {len(wide)} SCADA timestamps x "
            f"{wide.shape[1] - 1} signals. " + interval_sentence(event_start, lines.to_dict())
            + " This is a time association only, not a cause."
            + (f" Part of the window falls on day(s) not loaded: {not_loaded}." if not_loaded else "")
            + (f" Other alarms starting in the same second: {ev[1:]} (same window)." if len(ev) > 1 else ""))
    return wide.reset_index(), note


# run_all: the planned examples from the proposal; writes one CSV per query and results.md
# (the report quotes these files). utf-8-sig adds a BOM so Excel opens the CSV correctly.
# run_all：运行提案中的预设示例，每个查询写一个 CSV，并写 results.md（报告引用这些文件）。
# utf-8-sig 会加 BOM，便于 Excel 正确打开 CSV。
def run_all(G):
    RES_DIR.mkdir(parents=True, exist_ok=True)
    md = ["# Task 1 query results", ""]
    for name, fn, kwargs, title in [
        ("q1_gearbox_kelmarsh6_2021-02-05", q1, {}, "Q1. Which gearbox measurements are available for Kelmarsh 6 on an alarm day (2021-02-05)?"),
        ("q2_code1050", q2, {}, "Q2. When did the turbines report alarm code 1050?"),
        ("q2_code1700", q2, {"code": 1700}, "Q2 (second example). When did the turbines report alarm code 1700?"),
        ("q3_kelmarsh6_2021-02-05_0833", q3, {}, "Q3. What did the sensors record near the Kelmarsh 6 alarm at 2021-02-05 08:33:07?"),
    ]:
        df, note = fn(G, **kwargs)
        df.to_csv(RES_DIR / f"{name}.csv", index=False, encoding="utf-8-sig")
        md += [f"## {title}", "", note, "", f"Saved: `output/results/{name}.csv` ({len(df)} rows)", ""]
        if len(df):
            md += [df.head(12).to_markdown(index=False), ""]
    (RES_DIR / "results.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("query", nargs="?", choices=["q1", "q2", "q3"])
    ap.add_argument("--turbine", type=int, default=6)
    ap.add_argument("--day", default="2021-02-05")
    ap.add_argument("--component", default="gearbox")
    ap.add_argument("--code", type=int, default=1050)
    ap.add_argument("--event-start", default="2021-02-05 08:33:07")
    ap.add_argument("--event-id", help="choose the alarm by id, e.g. event:Kelmarsh_6:L864 (q3)")
    a = ap.parse_args()
    G = load_graph()
    if a.query is None:
        run_all(G)
    else:
        df, note = {"q1": lambda: q1(G, a.turbine, a.day, a.component),
                    "q2": lambda: q2(G, a.code),
                    "q3": lambda: q3(G, a.turbine, a.event_start, event_id=a.event_id)}[a.query]()
        print(note)
        print(df.to_string(index=False))

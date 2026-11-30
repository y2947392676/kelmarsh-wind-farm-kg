"""Task 1 graph checks.

Usage:  python checks.py
Output: output/checks/check_report.md, output/checks/fact_verification_sample.csv

运行 Task 1 图谱检查，生成检查报告和事实抽样表。

What is checked and why (these are the Task 1 quality requirements):
  check_nodes        every node has a known type, the right id prefix, its required properties
                     and its provenance (source_file, source_line)
  check_edges        every edge type is allowed between these two node types and has provenance
  check_cardinality  an Observation belongs to exactly 1 turbine and 1 signal; an Event to exactly
                     1 turbine and 1 code (otherwise a query could return a value twice)
  check_idempotency  rebuilding from the raw files gives the same graph, property by property,
                     and importing the Status files again adds nothing
  sample_facts       50 facts drawn at random (fixed seed) and re-read from the cited CSV line;
                     the author then fills human_verdict after opening the original file
检查什么、为什么（对应 Task 1 的质量要求）：
  check_nodes：每个节点类型已知、ID 前缀正确、必填属性齐全、带来源（source_file、source_line）；
  check_edges：每条边的类型在这两种节点之间是允许的，并且带来源；
  check_cardinality：每个观测恰好属于 1 台风机和 1 个信号，每个事件恰好属于 1 台风机和 1 个代码
                     （否则查询可能把同一个值返回两次）；
  check_idempotency：从原始文件重建得到逐属性相同的图，再次导入 Status 文件不会增加任何内容；
  sample_facts：用固定随机种子抽 50 条事实，回读引用的 CSV 行；作者打开原始文件后填写 human_verdict。
"""
from __future__ import annotations

import csv
import json
import random
from collections import Counter, defaultdict

import pandas as pd

from build import build, load_events
from kg_common import (DATA_DIR, EDGE_SCHEMA, ID_PREFIX, MANUAL_TABLE, NODE_SCHEMA, OUT_DIR,
                       load_graph)

CHECK_DIR = OUT_DIR / "checks"
# Fixed seed: the same 50 facts are drawn every run, so the author's manual verdicts stay
# attached to the same rows when the checks are re-run.
# 固定随机种子：每次运行都抽到同样的 50 条事实，重新运行检查时作者的人工判定仍对应原来的行。
SAMPLE_SIZE = 50
SEED = 42


# check_nodes(G) -> list of (node id, problem). An empty list means the node layer is valid.
# check_nodes(G) -> (节点 ID, 问题) 列表；列表为空表示节点层全部合法。
def check_nodes(G):
    problems = []
    for nid, d in G.nodes(data=True):
        t = d.get("type")
        if t not in NODE_SCHEMA:
            problems.append((nid, f"unknown type {t}"))
            continue
        if not nid.startswith(ID_PREFIX[t]):
            problems.append((nid, f"id prefix does not match type {t}"))
        for p in NODE_SCHEMA[t] + ["source_file", "source_line"]:
            if d.get(p) in (None, ""):
                problems.append((nid, f"missing required property '{p}'"))
    return problems


# check_edges(G) -> list of (source, relationship, target, problem). The edge key must equal its
# type (that is how build.py prevents duplicate edges), so a mismatch is reported too.
# check_edges(G) -> (起点, 关系, 终点, 问题) 列表。边的 key 必须等于其类型（build.py 靠这一点
# 防止重复边），不一致也会报告。
def check_edges(G):
    problems = []
    for u, v, k, d in G.edges(keys=True, data=True):
        rel = d.get("type")
        if rel not in EDGE_SCHEMA or k != rel:
            problems.append((u, rel, v, "unknown relationship / key mismatch"))
            continue
        if (G.nodes[u].get("type"), G.nodes[v].get("type")) != EDGE_SCHEMA[rel]:
            problems.append((u, rel, v, "endpoint types not allowed"))
        if not d.get("source_file") or not d.get("source_line"):
            problems.append((u, rel, v, "missing provenance"))
    return problems


def check_cardinality(G):
    """Every Observation: 1 turbine, 1 signal. Every Event: 1 turbine, 1 code. / 每条观测连接一台风机和一个信号；每个事件连接一台风机和一个代码。"""
    bad = Counter()
    for nid, d in G.nodes(data=True):
        if d["type"] == "Observation":
            ins = [k for _, _, k in G.in_edges(nid, keys=True)]
            outs = [k for _, _, k in G.out_edges(nid, keys=True)]
            if ins != ["HAS_OBSERVATION"] or outs != ["OF_SIGNAL"]:
                bad["Observation"] += 1
        elif d["type"] == "Event":
            ins = [k for _, _, k in G.in_edges(nid, keys=True)]
            outs = [k for _, _, k in G.out_edges(nid, keys=True)]
            if ins != ["HAS_EVENT"] or outs != ["HAS_CODE"]:
                bad["Event"] += 1
    return dict(bad)


def check_idempotency(G_saved):
    """Rebuild from the raw files twice; re-import events into an already built graph. / 从原始文件重建两次，并对已建好的图再导入一次事件。"""
    # Needs the raw data (it rebuilds from the CSV files). Returns a dict that goes verbatim
    # into the "Repeated import" section of check_report.md. Expected values: all True / 0, and
    # the node and edge counts unchanged after the second import.
    # 需要原始数据（会从 CSV 重建）。返回的字典原样写进 check_report.md 的“重复导入”一节。
    # 期望结果：全部为 True 或 0，第二次导入前后节点数和边数不变。
    b, _ = build()
    same_nodes = set(b.G.nodes) == set(G_saved.nodes)
    same_edges = (set(b.G.edges(keys=True)) == set(G_saved.edges(keys=True)))
    # compare every property, not only the id sets
    # 比较各项属性及 ID 集合。
    node_attr_diff = sum(1 for n, d in b.G.nodes(data=True) if G_saved.nodes.get(n) != d) if same_nodes else None
    edge_attr_diff = (sum(1 for u, v, k, d in b.G.edges(keys=True, data=True)
                          if G_saved.edges[u, v, k] != d) if same_edges else None)
    n0, e0 = b.G.number_of_nodes(), b.G.number_of_edges()
    load_events(b)  # second import of the same Status files / 再次导入相同的 Status 文件。
    return {"rebuild_identical_nodes": same_nodes, "rebuild_identical_edges": same_edges,
            "rebuild_nodes_with_different_properties": node_attr_diff,
            "rebuild_edges_with_different_properties": edge_attr_diff,
            "nodes_after_reimport": (n0, b.G.number_of_nodes()),
            "edges_after_reimport": (e0, b.G.number_of_edges()),
            "conflicts_after_reimport": len(b.log["node_conflicts"])}


# read_lines(path, line numbers) -> {line number: raw text}. Reads the file once and stops as
# soon as all wanted lines are found (the SCADA files are large).
# read_lines(路径, 行号集合) -> {行号: 原始文本}。只读一遍文件，找齐所需行后立即停止（SCADA 文件很大）。
def read_lines(path, wanted: set[int]) -> dict[int, str]:
    out = {}
    with open(path, encoding="utf-8") as fh:
        for i, line in enumerate(fh, start=1):
            if i in wanted:
                out[i] = line.rstrip("\n")
                if len(out) == len(wanted):
                    break
    return out


def sample_facts(G):
    """Stratified random sample of graph facts, each re-read from the cited source line. / 分层随机抽取图谱事实，逐条回读引用的源数据行。"""
    rng = random.Random(SEED)
    by_type = defaultdict(list)
    for u, v, k, d in G.edges(keys=True, data=True):
        by_type[k].append((u, v, d))
    # Stratified: each relationship type gets a fixed share, so the rare types (11 MEASURES_ON)
    # are checked too instead of being drowned by 413,879 observations. Edges are sorted first
    # so the sample does not depend on the insertion order.
    # 分层抽样：每种关系固定抽若干条，稀有类型（11 条 MEASURES_ON）也能被检查到，不会被
    # 41.4 万条观测淹没。抽样前先排序，使结果与插入顺序无关。
    plan = {"HAS_OBSERVATION": 25, "HAS_EVENT": 10, "HAS_CODE": 10, "MEASURES_ON": 5}
    facts = []
    for rel, n in plan.items():
        for u, v, d in rng.sample(sorted(by_type[rel], key=lambda x: (x[0], x[1])), n):
            facts.append((rel, u, v, d))

    wanted = defaultdict(set)
    for _, _, _, d in facts:
        wanted[d["source_file"]].add(int(d["source_line"]))
    raw = {}
    for fname, lines in wanted.items():
        path = MANUAL_TABLE if fname == MANUAL_TABLE.name else DATA_DIR / fname
        raw[fname] = read_lines(path, lines)

    # For each fact: parse the cited line and compare the field(s) that the fact claims.
    # auto_match is the machine comparison; human_verdict / human_note are left empty for the
    # author (the report counts both separately).
    # 对每条事实：解析引用的行，比较事实所声称的字段。auto_match 是机器比较结果；
    # human_verdict / human_note 留空由作者填写（报告分别统计两者）。
    rows = []
    for rel, u, v, d in facts:
        line = raw[d["source_file"]][int(d["source_line"])]
        fields = next(csv.reader([line]))
        if rel == "HAS_OBSERVATION":
            o = G.nodes[v]
            sig = next(iter(G.successors(v)))
            ci = G.nodes[sig]["column_index"]
            claim = f"{G.nodes[u]['name']} @ {o['time']} {G.nodes[sig]['name']} = {o['value']}"
            ok = fields[0] == o["time"] and abs(float(fields[ci]) - o["value"]) < 1e-9
            where = f"column 1 (Date and time) | column {ci + 1} ({G.nodes[sig]['scada_column']})"
            shown = f"{fields[0]} | {fields[ci]}"
        elif rel == "HAS_EVENT":
            e = G.nodes[v]
            claim = f"{G.nodes[u]['name']} {e['status']} event starting {e['start']}"
            ok = fields[0] == e["start"] and fields[3] == e["status"]
            where, shown = "column 1 (Timestamp start) | column 4 (Status)", f"{fields[0]} | {fields[3]}"
        elif rel == "HAS_CODE":
            c = G.nodes[v]
            claim = f"event {u} has code {c['code']} '{c['message']}'"
            ok = int(fields[4]) == c["code"] and fields[5] == c["message"]
            where, shown = "column 5 (Code) | column 6 (Message)", f"{fields[4]} | {fields[5]}"
        else:  # MEASURES_ON, manual table / 人工映射表中的 MEASURES_ON 关系。
            claim = f"{u} MEASURES_ON {v}"
            ok = fields[1] == u and fields[2] == v
            where = "column 2 (signal_id) | column 3 (component_id) | column 5 (justification)"
            shown = f"{fields[1]} | {fields[2]} | {fields[4]}"
        rows.append({"relationship": rel, "graph_claim": claim, "source_file": d["source_file"],
                     "source_line": d["source_line"], "evidence": d["evidence"],
                     "source_columns": where, "source_values": shown,
                     "raw_line_excerpt": line[:160], "auto_match": ok,
                     "human_verdict": "", "human_note": ""})
    return pd.DataFrame(rows)


# check_time_convention(G) -> dict for the "Timestamp convention" section of check_report.md.
# Question: does a SCADA row stamped t cover [t, t+10) (interval start) or [t-10, t) (interval end)?
# The files do not say, so the rotor speed around Stop events is used as a test:
#   - take Stop events whose start is inside an interval (not exactly on a stamp) and whose rotor
#     was running in the row before (>= RUNNING_RPM), with all three rows present;
#   - under "interval start" the row stamped floor(start) contains the stop, so its mean speed
#     should already drop; under "interval end" that row ends before the stop and should look like
#     the row before, with the drop only in the next row.
# A drop = below DROP_RATIO x the previous row. Wind can also change between rows, so this is a
# count, not a proof; the two named Kelmarsh 6 examples are reported with their SCADA lines.
# check_time_convention(G) -> 字典，写入 check_report.md 的“时间戳约定”一节。
# 问题：时间戳为 t 的 SCADA 行代表 [t, t+10)（区间起点）还是 [t-10, t)（区间终点）？文件没有写明，
# 因此用 Stop 事件前后的转子转速来检验：
#   - 取开始时刻落在区间内部（不恰好在时间戳上）、前一行转子仍在运转（>= RUNNING_RPM）、且三行都存在的 Stop 事件；
#   - 按“区间起点”，时间戳为 floor(开始) 的行包含这次停机，平均转速应已下降；按“区间终点”，该行在停机前就结束，
#     应与前一行相近，下降只出现在下一行。
# “下降”指低于前一行的 DROP_RATIO 倍。相邻两行之间风速也会变化，所以这是计数而非证明；
# 另外列出 Kelmarsh 6 的两个具体例子及其 SCADA 行号。
RUNNING_RPM = 5.0
DROP_RATIO = 0.8


def check_time_convention(G):
    from datetime import datetime, timedelta
    from kg_common import scada_interval
    fmt = "%Y-%m-%d %H:%M:%S"
    rpm = {}
    for nid, d in G.nodes(data=True):
        if d["type"] == "Observation" and next(iter(G.successors(nid))) == "signal:rotor_speed":
            rpm[(next(iter(G.predecessors(nid))), d["time"])] = (d["value"], d["source_line"])

    def row(tid, t):
        return rpm.get((tid, t.strftime(fmt)))

    counts = Counter()
    offsets = defaultdict(list)  # seconds from the row stamp to the stop / 停机距行时间戳的秒数
    for tid, eid, k in G.edges(keys=True):
        if k != "HAS_EVENT" or G.nodes[eid]["status"] != "Stop":
            continue
        start = G.nodes[eid]["start"]
        f = datetime.strptime(scada_interval(start)[0], fmt)
        if f.strftime(fmt) == start:
            continue
        prev, cur, nxt = row(tid, f - timedelta(minutes=10)), row(tid, f), row(tid, f + timedelta(minutes=10))
        if not (prev and cur and nxt) or prev[0] < RUNNING_RPM:
            continue
        if cur[0] < DROP_RATIO * prev[0]:
            group = "drop_in_row_containing_stop"
        elif nxt[0] < DROP_RATIO * cur[0]:
            group = "drop_only_in_next_row"
        else:
            group = "no_drop"
        counts[group] += 1
        offsets[group].append((datetime.strptime(start, fmt) - f).seconds)

    def example(tid, eid, stamp):
        v, line = rpm[(tid, stamp)]
        return {"event": eid, "event_start": G.nodes[eid]["start"], "row_stamp": stamp,
                "rotor_speed_rpm": round(v, 2), "scada_source_line": line}

    t6 = "turbine:Kelmarsh_6"
    ex = []
    for eid, stamp in (("event:Kelmarsh_6:L834", "2021-02-05 08:20:00"),
                       ("event:Kelmarsh_6:L874", "2021-02-05 08:50:00")):
        if eid in G and (t6, stamp) in rpm:
            ex.append(example(t6, eid, stamp))
    return {"stops_tested": sum(counts.values()), **{g: counts.get(g, 0) for g in
            ("drop_in_row_containing_stop", "drop_only_in_next_row", "no_drop")},
            "median_seconds_into_interval": {g: sorted(v)[len(v) // 2] for g, v in offsets.items()},
            "examples": ex}


# statistics(G) -> observations per signal, events per (turbine, status), missing slots per
# signal (from build_log/missing_values.csv). Used for the tables in check_report.md.
# statistics(G) -> 每个信号的观测数、每个（风机, 状态）的事件数、每个信号的缺失数
# （来自 build_log/missing_values.csv），用于 check_report.md 中的表格。
def statistics(G):
    obs_per_signal = Counter()
    for nid, d in G.nodes(data=True):
        if d["type"] == "Observation":
            obs_per_signal[next(iter(G.successors(nid)))] += 1
    events = Counter()
    for u, v, k in G.edges(keys=True):
        if k == "HAS_EVENT":
            events[(G.nodes[u]["name"], G.nodes[v]["status"])] += 1
    miss = pd.read_csv(OUT_DIR / "build_log" / "missing_values.csv")
    return obs_per_signal, events, miss.groupby("signal").size().to_dict()


def main():
    CHECK_DIR.mkdir(parents=True, exist_ok=True)
    G = load_graph()
    summary = json.loads((OUT_DIR / "build_summary.json").read_text(encoding="utf-8"))
    node_p, edge_p, card = check_nodes(G), check_edges(G), check_cardinality(G)
    idem = check_idempotency(G)
    sample = sample_facts(G)
    # Merge on (relationship, claim, file, line): re-running the checks must not erase the
    # manual verdicts that are already in the CSV.
    # 按（关系, 事实, 文件, 行号）合并：重新运行检查不能抹掉 CSV 中已有的人工判定。
    old_path = CHECK_DIR / "fact_verification_sample.csv"
    if old_path.exists():  # never overwrite verdicts a person already entered / 保留已人工填写的判定。
        old = pd.read_csv(old_path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
        key = ["relationship", "graph_claim", "source_file", "source_line"]
        sample["source_line"] = sample["source_line"].astype(str)
        kept = old[key + ["human_verdict", "human_note"]]
        sample = sample.drop(columns=["human_verdict", "human_note"]).merge(kept, on=key, how="left")
        sample[["human_verdict", "human_note"]] = sample[["human_verdict", "human_note"]].fillna("")
    sample.to_csv(CHECK_DIR / "fact_verification_sample.csv", index=False, encoding="utf-8-sig")
    obs_per_signal, events, miss = statistics(G)
    rejected = pd.read_csv(OUT_DIR / "build_log" / "rejected_records.csv")

    L = ["# Task 1 graph check report", "",
         f"Graph built at {summary['built_at_utc']} from `{summary['data_dir']}`.", "",
         "## Statistics", "",
         f"- Nodes: {summary['nodes']:,}; edges: {summary['edges']:,}",
         f"- Nodes by type: {summary['nodes_by_type']}",
         f"- Edges by type: {summary['edges_by_type']}",
         f"- Alarm days loaded (Stop/Warning start in 2021): {summary['alarm_days']}",
         "", "| Turbine | Status | Events |", "|---|---|---|"]
    L += [f"| {t} | {s} | {c} |" for (t, s), c in sorted(events.items())]
    L += ["", "| Signal | Observations | Missing (NaN) slots |", "|---|---|---|"]
    L += [f"| {s} | {c:,} | {miss.get(s, 0):,} |" for s, c in sorted(obs_per_signal.items())]
    L += ["", "## Integrity checks", "",
          f"- Unique ids: guaranteed by graph keys; conflicting re-inserts of an existing id: "
          f"{summary['log_counts']['node_conflicts']} (includes code-message conflicts)",
          f"- Node problems (id prefix / required properties / provenance): {len(node_p)}",
          f"- Edge problems (allowed types / existing endpoints / provenance): {len(edge_p)}",
          f"- Edges rejected during build: {summary['log_counts']['rejected_edges']}",
          f"- Cardinality violations: {card or 'none'}",
          f"- Exact duplicate Stop/Warning rows skipped: {summary['log_counts']['duplicate_records']}",
          f"- Identical repeated inserts absorbed: {summary['repeated_identical_inserts']}",
          "- Records outside the schema scope (not imported):"]
    L += [f"  - {r.source_file}: {r.reason}" for r in rejected.itertuples()]
    L += ["", "## Repeated import", "", f"```\n{json.dumps(idem, indent=2)}\n```", "",
          "## Fact sample against sources", "",
          f"{len(sample)} facts (seed {SEED}, stratified by relationship) were re-read from the "
          f"cited source line: {int(sample.auto_match.astype(str).eq('True').sum())}/{len(sample)} "
          "match automatically.", "",
          f"Manual check by a person (`human_verdict` in `fact_verification_sample.csv`): "
          f"{int(sample.human_verdict.astype(str).str.strip().ne('').sum())}/{len(sample)} filled; "
          f"{int(sample.human_verdict.astype(str).str.lower().str.strip().eq('correct').sum())} marked correct, "
          f"{int(sample.human_verdict.astype(str).str.lower().str.strip().eq('wrong').sum())} marked wrong.", ""]
    tc = check_time_convention(G)
    L += ["## Timestamp convention (assumption inferred from the data)", "",
          "The files state UTC and 10-minute rows but not which end of the interval a stamp marks. "
          "This project reads a row stamped t as [t, t + 10 min) UTC (`data/dataset_meta.json`). "
          "Test with the rotor speed around Stop events (rotor running before, stop inside an interval): "
          "under this reading the row stamped at the stop's interval already shows the drop.", "",
          f"- Stop events tested: {tc['stops_tested']}",
          f"- Rotor speed already drops in the row stamped at the start of the stop's interval: "
          f"{tc['drop_in_row_containing_stop']}",
          f"- Drop only in the following row (what 'stamp = interval end' predicts): {tc['drop_only_in_next_row']}",
          f"- No drop in either row: {tc['no_drop']}",
          f"- Median seconds from the row stamp to the stop, per group: {tc['median_seconds_into_interval']}",
          "", "| Event | Stop starts (UTC) | Row stamp | Rotor speed (RPM) | SCADA line |", "|---|---|---|---|---|"]
    L += [f"| {e['event']} | {e['event_start']} | {e['row_stamp']} | {e['rotor_speed_rpm']} | {e['scada_source_line']} |"
          for e in tc["examples"]]
    L += ["", "Stops in the 'following row only' group happen late in their interval (see the median "
          "seconds above, out of 600), so under the interval-start reading only the last minutes of "
          "that row are stopped and its mean barely moves. Under 'interval end', the drops of the first "
          "group would fall in a row that ends before the stop starts.", "",
          "This supports the interval-start reading but is an inference, not a statement of the "
          "data publisher; Q3 notes and the web charts say so.", ""]
    for p in node_p[:20] + edge_p[:20]:
        L.append(f"- PROBLEM: {p}")
    (CHECK_DIR / "check_report.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()

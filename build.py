"""Task 1: build the initial Kelmarsh knowledge graph from structured CSV records.

Usage:  python build.py
Output: output/graph_task1.pkl, output/nodes.csv.gz, output/edges.csv.gz,
        output/build_log/*.csv (rejected / duplicate / missing records), output/build_summary.json

从结构化 CSV 构建 Task 1 的 Kelmarsh 初始知识图谱，保存图、节点、边、导入日志与构建摘要。

Pipeline (the order matters, each step needs the nodes of the previous one):
  1. load_turbines                Turbine_Data header         -> 2 Turbine nodes
  2. load_signals_and_components  SCADA header + manual table -> 13 Signal, 7 Component, 11 MEASURES_ON
  3. load_events                  Status file (Stop/Warning)  -> Event + EventCode, and the alarm days
  4. load_observations            Turbine_Data rows on alarm days only -> Observation nodes
  5. export                       pickle + nodes/edges CSV + build_log + build_summary.json
Every node and edge carries source_file and source_line, so any fact can be traced back to one
line of the original CSV (the manual check of 50 facts and the web "evidence" drawer rely on this).

流程（顺序不能换，后一步要用到前一步建好的节点）：
  1. load_turbines：读 Turbine_Data 文件头，建 2 个风机节点；
  2. load_signals_and_components：读 SCADA 表头和人工映射表，建 13 个信号、7 个部件和 11 条 MEASURES_ON；
  3. load_events：读 Status 文件中的 Stop/Warning 行，建事件和事件代码，并得到“告警日”；
  4. load_observations：只读告警日的 SCADA 行，建观测节点；
  5. export：保存 pickle、节点/边 CSV、导入日志和构建摘要。
每个节点和每条边都带 source_file 与 source_line，任何一条事实都能追溯到原始 CSV 的某一行；
50 条人工核对和网页的“原文”抽屉都依赖这一点。
"""
from __future__ import annotations

import csv
import json
import math
from collections import Counter
from datetime import datetime, timezone

import networkx as nx
import pandas as pd

from kg_common import (DATA_DIR, EDGE_SCHEMA, EVENT_STATUSES, ID_PREFIX, MANUAL_TABLE,
                       NODE_SCHEMA, OUT_DIR, SCOPE_YEAR, TURBINES, find_file, read_header,
                       save_graph, turbine_id)


class GraphBuilder:
    """Wraps a MultiDiGraph and enforces the schema on every insert.

    Node ids are deterministic, so importing the same record twice changes nothing
    (repeated imports are idempotent). Conflicting re-imports are logged, not overwritten.

    封装 MultiDiGraph，在插入时验证模式。确定性的节点 ID 使重复导入幂等；冲突会记录在日志中。
    """

    # Why a MultiDiGraph: relationships are directed (Turbine -> Event), and the relationship
    # type is used as the edge key, so two different relationship types between the same
    # nodes can coexist while the same type cannot be inserted twice.
    # 为什么用 MultiDiGraph：关系有方向（风机 -> 事件）；关系类型作为边的 key，
    # 同一对节点之间可以有不同类型的边，但同一类型的边不会重复插入。
    #
    # self.log collects every record that was NOT turned into a fact, with its source line;
    # export() writes each list to output/build_log/<name>.csv, so nothing disappears silently.
    # self.log 记录所有没有变成事实的记录及其来源行，export() 会把每个列表写到
    # output/build_log/<name>.csv，保证没有数据被静默丢弃。
    def __init__(self):
        self.G = nx.MultiDiGraph()
        self.log = {"rejected_edges": [], "node_conflicts": [], "rejected_records": [],
                    "duplicate_records": [], "missing_values": []}
        self.repeat_node = 0
        self.repeat_edge = 0

    # add_node(id, type, source file, source line, properties) -> None
    # Input: a deterministic id such as "event:Kelmarsh_6:L842". Behaviour on a repeated id:
    #   * same properties  -> counted in repeat_node, graph unchanged (idempotent import);
    #   * other properties -> the first version is kept and the difference is logged in
    #     node_conflicts (a fact is never overwritten silently).
    # add_node(ID, 类型, 来源文件, 来源行, 属性) -> 无返回值
    # 输入是确定性的 ID，例如 "event:Kelmarsh_6:L842"。遇到重复 ID 时：
    #   * 属性相同：只计入 repeat_node，图不变（重复导入幂等）；
    #   * 属性不同：保留第一次的版本，把差异写入 node_conflicts（从不静默覆盖事实）。
    def add_node(self, nid: str, ntype: str, source_file: str, source_line: int, **props):
        assert ntype in NODE_SCHEMA and nid.startswith(ID_PREFIX[ntype]), (nid, ntype)
        attrs = {"type": ntype, "source_file": source_file, "source_line": source_line, **props}
        if nid in self.G:
            old = self.G.nodes[nid]
            diff = {k: (old.get(k), v) for k, v in props.items() if old.get(k) != v}
            if diff:
                self.log["node_conflicts"].append({"id": nid, "diff": json.dumps(diff, default=str),
                                                   "kept_source_line": old["source_line"],
                                                   "ignored_source_line": source_line})
            else:
                self.repeat_node += 1
            return
        self.G.add_node(nid, **attrs)

    # add_edge(source id, relationship, target id, source file, line, evidence) -> bool
    # Checks, in this order: the relationship type exists in EDGE_SCHEMA, both endpoints exist,
    # and the endpoint types match the schema (e.g. HAS_CODE must go Event -> EventCode).
    # A failing edge is logged in rejected_edges and False is returned; nothing is added.
    # evidence = "csv_field" (read from a CSV cell) or "manual" (from the hand-made table).
    # add_edge(起点, 关系, 终点, 来源文件, 行号, 证据类型) -> bool
    # 依次检查：关系类型在 EDGE_SCHEMA 中、两个端点都已存在、端点类型符合模式
    # （例如 HAS_CODE 只能是 事件 -> 事件代码）。不符合时写入 rejected_edges 并返回 False，不加边。
    # evidence 为 "csv_field"（来自 CSV 单元格）或 "manual"（来自人工映射表）。
    def add_edge(self, u: str, rel: str, v: str, source_file: str, source_line: int,
                 evidence: str = "csv_field", **props) -> bool:
        reason = None
        if rel not in EDGE_SCHEMA:
            reason = "unknown relationship"
        elif u not in self.G or v not in self.G:
            reason = "endpoint missing"
        elif (self.G.nodes[u]["type"], self.G.nodes[v]["type"]) != EDGE_SCHEMA[rel]:
            reason = f"type mismatch {self.G.nodes[u]['type']}->{self.G.nodes[v]['type']}"
        if reason:
            self.log["rejected_edges"].append({"u": u, "rel": rel, "v": v, "reason": reason,
                                               "source_file": source_file, "source_line": source_line})
            return False
        if self.G.has_edge(u, v, key=rel):
            self.repeat_edge += 1
            return True
        self.G.add_edge(u, v, key=rel, type=rel, source_file=source_file,
                        source_line=source_line, evidence=evidence, **props)
        return True


# ------------------------------------------------------------------ loaders
# 数据加载
# load_turbines: one Turbine node per turbine in scope (Kelmarsh 1 and 6).
# Input: the '#' metadata lines at the top of each Turbine_Data file ("# Turbine: Kelmarsh 6",
# "# Turbine type: ...", "# Time zone: UTC"). The node's source line is the "Turbine" header line;
# the lines of the other properties are kept in property_source_lines, so each one is traceable.
# load_turbines：范围内每台风机（Kelmarsh 1 和 6）建一个风机节点。
# 输入是 Turbine_Data 文件顶部以 '#' 开头的元数据行（风机名、机型、时区）。节点的来源行是
# “Turbine” 那一行；其他属性所在的行号保存在 property_source_lines 中，每个属性都可追溯。
def load_turbines(b: GraphBuilder):
    for n in TURBINES:
        path = find_file("Turbine_Data", n)
        meta, _, _ = read_header(path)
        name, line = meta["Turbine"]
        model, model_line = meta["Turbine type"]
        tz, tz_line = meta.get("Time zone", ("", 0))
        b.add_node(turbine_id(n), "Turbine", path.name, line, name=name, model=model,
                   greenbyte_file_id=path.stem.rsplit("_", 1)[-1], time_zone=tz,
                   # header line of each property (greenbyte_file_id comes from the file name)
                   # 每个属性的表头行；greenbyte_file_id 来自文件名。
                   property_source_lines=f"name:{line};model:{model_line};time_zone:{tz_line}")


def load_signals_and_components(b: GraphBuilder):
    """Signals = the 13 selected SCADA columns; Signal->Component from the manual starter table. / 选取 13 个 SCADA 通道作为信号，按人工映射表建立信号与部件的关系。"""
    # Signals come from the SCADA column header of the first turbine (both turbines share the
    # same column layout). column_index is stored so load_observations can read exactly these
    # 13 of the ~300 columns. A table row whose column is not in the header is rejected and
    # logged instead of creating a signal that has no data.
    # 信号来自第一台风机 SCADA 文件的列名行（两台风机列结构相同）。保存 column_index，
    # 让 load_observations 只读这 13 列（原文件约 300 列）。映射表中某一列在表头里找不到时，
    # 该行被拒收并记录，不会建出一个没有数据的信号。
    table = pd.read_csv(MANUAL_TABLE, dtype=str, keep_default_na=False)
    ref_file = find_file("Turbine_Data", TURBINES[0])
    _, hdr_line, cols = read_header(ref_file)
    for i, row in table.iterrows():
        line = i + 2  # header is line 1 of the manual table / 人工映射表的第 1 行为表头。
        col = row.scada_column
        if col not in cols:
            b.log["rejected_records"].append({"source_file": MANUAL_TABLE.name, "source_line": line,
                                              "reason": f"column not in SCADA header: {col}"})
            continue
        # "Gear oil temperature (°C)" -> name "Gear oil temperature", unit "°C"
        # 例如 "Gear oil temperature (°C)" 拆成名称 "Gear oil temperature" 和单位 "°C"。
        name, unit = col.rsplit(" (", 1)
        b.add_node(row.signal_id, "Signal", ref_file.name, hdr_line, name=name,
                   unit=unit.rstrip(")"), scada_column=col, column_index=cols.index(col))
        # Signals such as wind speed or power have no component in the table: they stay as
        # Signal nodes without MEASURES_ON (13 signals, 11 links).
        # 风速、功率等信号在映射表中没有部件，只建信号节点、不建 MEASURES_ON（13 个信号、11 条关系）。
        if row.component_id:
            b.add_node(row.component_id, "Component", MANUAL_TABLE.name, line,
                       name=row.component_name)
            b.add_edge(row.signal_id, "MEASURES_ON", row.component_id, MANUAL_TABLE.name, line,
                       evidence="manual", justification=row.justification)
    return table


def load_events(b: GraphBuilder) -> dict[int, set]:
    """Stop/Warning rows -> Event + EventCode. Returns alarm days per turbine. / 将 Stop 和 Warning 行导入为事件及事件代码，返回每台风机的告警日期。"""
    # Event id = "event:Kelmarsh_<n>:L<line>" (the line in the Status file). Why the line and
    # not the start time: several alarms can start in the same second (e.g. Kelmarsh 6, codes
    # 1050 and 3570 at 2021-02-05 08:40:36, lines 863 and 864), so the time is not unique, while
    # the source line always is. It is also
    # stable: re-running the build on the same file gives the same ids.
    # 事件 ID 为 "event:Kelmarsh_<n>:L<行号>"（Status 文件中的行号）。不用开始时间做 ID，是因为
    # 同一秒可能开始多条告警（例如 Kelmarsh 6 在 2021-02-05 08:40:36 的 1050 和 3570，第 863、864 行），
    # 时间不唯一，而来源行一定唯一；
    # 同一文件重新构建得到的 ID 也完全一样。
    #
    # Returns {turbine number: set of dates in 2021 with at least one Stop/Warning}. These
    # "alarm days" decide which SCADA rows are loaded (see load_observations).
    # 返回 {风机编号: 2021 年内至少有一条 Stop/Warning 的日期集合}，这些“告警日”决定
    # 哪些 SCADA 行会被载入（见 load_observations）。
    alarm_days = {}
    for n in TURBINES:
        path = find_file("Status", n)
        _, hdr_line, _ = read_header(path)
        df = pd.read_csv(path, skiprows=hdr_line - 1, skip_blank_lines=False, dtype=str,
                         keep_default_na=False)
        # pandas row 0 is the first line after the header -> file line = index + header line + 1.
        # skip_blank_lines=False keeps the index aligned with the file even if a line is empty.
        # pandas 第 0 行是表头后的第一行，所以文件行号 = 索引 + 表头行号 + 1；
        # skip_blank_lines=False 保证遇到空行时索引仍与文件行号对齐。
        df["_line"] = df.index + hdr_line + 1
        # Other statuses (e.g. Informational) are outside the agreed scope: logged once per status
        # with a row count, not row by row.
        # 其他状态（如 Informational）不在约定范围内：按状态汇总条数记录一次，不逐行记录。
        out_of_scope = Counter(df.loc[~df.Status.isin(EVENT_STATUSES), "Status"])
        for st, cnt in out_of_scope.items():
            b.log["rejected_records"].append({"source_file": path.name, "source_line": "",
                                              "reason": f"status '{st}' outside scope ({cnt} rows)"})
        df = df[df.Status.isin(EVENT_STATUSES)]
        seen, days = {}, set()
        tid = turbine_id(n)
        for r in df.to_dict("records"):
            line = int(r["_line"])
            t0, t1 = r["Timestamp start"], r["Timestamp end"]
            # A row with a bad timestamp or a non-numeric code is rejected with the parser error.
            # 时间戳格式错误或代码不是数字的行会被拒收，并记录解析错误。
            try:
                start = datetime.strptime(t0, "%Y-%m-%d %H:%M:%S")
                datetime.strptime(t1, "%Y-%m-%d %H:%M:%S")
                code = int(r["Code"])
            except (ValueError, TypeError) as e:
                b.log["rejected_records"].append({"source_file": path.name, "source_line": line,
                                                  "reason": f"unparsable row: {e}"})
                continue
            key = (t0, t1, r["Status"], code)
            if key in seen:  # exact duplicate of an earlier row -> same real event / 与此前记录完全相同的行对应同一个事件。
                b.log["duplicate_records"].append({"source_file": path.name, "source_line": line,
                                                   "duplicate_of_line": seen[key]})
                continue
            seen[key] = line
            # The same code appears in many events -> one shared EventCode node ("code:1050");
            # add_node logs a conflict if a later row gives the same code another message.
            # 同一代码出现在许多事件中，共用一个事件代码节点（"code:1050"）；
            # 如果后面的行给同一代码写了不同的消息，add_node 会记录冲突。
            cid = f"code:{code}"
            b.add_node(cid, "EventCode", path.name, line, code=code, message=r["Message"])
            eid = f"event:Kelmarsh_{n}:L{line}"
            b.add_node(eid, "Event", path.name, line, start=t0, end=t1, duration=r["Duration"],
                       status=r["Status"], starts_in_scope=(start.year == SCOPE_YEAR))
            b.add_edge(tid, "HAS_EVENT", eid, path.name, line)
            b.add_edge(eid, "HAS_CODE", cid, path.name, line)
            # An alarm that started in 2020 but is still listed in the 2021 file is kept as an
            # Event (starts_in_scope = False) but does not make its day an alarm day.
            # 2020 年开始、但出现在 2021 文件里的告警仍作为事件保留（starts_in_scope = False），
            # 但它所在的日期不算告警日。
            if start.year == SCOPE_YEAR:
                days.add(start.date())
        alarm_days[n] = days
    return alarm_days


def load_observations(b: GraphBuilder, alarm_days: dict[int, set]):
    """One Observation per (turbine, 10-min timestamp, signal) on days with a Stop/Warning event. / 在告警日按风机、10 分钟时间点和信号分别创建观测节点。"""
    # Why only alarm days: a full year is 52,560 ten-minute rows x 13 signals per turbine.
    # The questions are about what happened around alarms, so loading the days that have an
    # alarm keeps the graph at ~414k observations while covering every alarm with its full day.
    # Consequence used by queries.py and the web app: a date that is not an alarm day is
    # "not loaded" (no data in the graph by design), which is different from "missing"
    # (the day is loaded but the CSV cell is empty -> logged in missing_values.csv).
    # 为什么只载入告警日：每台风机一整年有 52,560 个 10 分钟时刻 × 13 个信号。
    # 研究问题关注告警前后发生了什么，只载入有告警的日期，既覆盖每条告警所在的整天，
    # 又把图谱控制在约 41.4 万个观测。queries.py 和网页据此区分两种情况：
    # 非告警日是“未载入”（按设计图里就没有）；告警日中 CSV 单元格为空则是“缺失”
    # （写入 missing_values.csv）。
    signals = [(nid, d["column_index"], d["scada_column"]) for nid, d in b.G.nodes(data=True)
               if d["type"] == "Signal"]
    for n in TURBINES:
        path = find_file("Turbine_Data", n)
        _, hdr_line, cols = read_header(path)
        idx = [0] + [ci for _, ci, _ in signals]
        # usecols = timestamp column 0 + the 13 signal columns; header=None because the SCADA
        # header line starts with '#' and was already parsed by read_header.
        # usecols 只读第 0 列时间戳和 13 个信号列；SCADA 表头以 '#' 开头，已由 read_header 解析，
        # 所以这里 header=None。
        df = pd.read_csv(path, skiprows=hdr_line, header=None, usecols=idx,
                         skip_blank_lines=False, low_memory=False)
        df["_line"] = df.index + hdr_line + 1
        df["_ts"] = pd.to_datetime(df[0], format="%Y-%m-%d %H:%M:%S")
        # A repeated timestamp keeps its first row; the later rows are logged as duplicates.
        # 同一时间戳出现多次时保留第一行，后面的行记为重复记录。
        dup = df["_ts"].duplicated(keep="first")
        for line, first in zip(df.loc[dup, "_line"], df.loc[dup, 0]):
            b.log["duplicate_records"].append({"source_file": path.name, "source_line": int(line),
                                               "duplicate_of_line": f"timestamp {first}"})
        df = df[~dup & df["_ts"].dt.date.isin(alarm_days[n])]
        tid = turbine_id(n)
        G = b.G
        for sid, ci, col in signals:
            slug = sid.split(":", 1)[1]
            for ts, val, line in zip(df[0], df[ci], df["_line"]):
                line = int(line)
                # Empty cell on a loaded day = missing value: logged, no Observation node
                # (the graph never invents a value).
                # 已载入日期中的空单元格即缺失值：记录日志，不建观测节点（图谱从不编造数值）。
                if val is None or (isinstance(val, float) and math.isnan(val)):
                    b.log["missing_values"].append({"turbine": tid, "time": ts, "signal": sid,
                                                    "source_file": path.name, "source_line": line})
                    continue
                # Observation id = turbine + timestamp + signal, unique and stable across builds.
                # 观测 ID = 风机 + 时间戳 + 信号，唯一且每次构建都相同。
                oid = f"obs:Kelmarsh_{n}:{ts.replace(' ', 'T')}:{slug}"
                # direct inserts for speed; ids/types are guaranteed by construction and checked later
                # 直接插入提高速度；构建时确定 ID 和类型，随后统一校验。
                if oid in G:
                    b.repeat_node += 1
                    continue
                G.add_node(oid, type="Observation", time=ts, value=float(val),
                           source_file=path.name, source_line=line)
                G.add_edge(tid, oid, key="HAS_OBSERVATION", type="HAS_OBSERVATION",
                           source_file=path.name, source_line=line, evidence="csv_field")
                G.add_edge(oid, sid, key="OF_SIGNAL", type="OF_SIGNAL",
                           source_file=path.name, source_line=line, evidence="csv_field")


# export: writes the four kinds of output and returns the summary dict.
#   graph_task1.pkl      fast reload for queries.py / checks.py (88 MB, not in git)
#   nodes/edges.csv.gz   portable export kept in git; kg_common.graph_from_export rebuilds the
#                        graph from it when the raw data is not available
#   build_log/*.csv      every rejected, duplicate, conflicting or missing record
#   build_summary.json   counts used in the report and by the web app's overview page
# export：写出四类结果并返回摘要字典：
#   graph_task1.pkl：供 queries.py / checks.py 快速加载（88 MB，不进版本库）；
#   nodes/edges.csv.gz：进版本库的可移植导出，没有原始数据时 kg_common.graph_from_export 用它重建图；
#   build_log/*.csv：所有被拒收、重复、冲突或缺失的记录；
#   build_summary.json：报告和网页概况页使用的各项计数。
def export(b: GraphBuilder, alarm_days):
    OUT_DIR.mkdir(exist_ok=True)
    save_graph(b.G)
    nodes = pd.DataFrame([{"id": n, **d} for n, d in b.G.nodes(data=True)])
    nodes.to_csv(OUT_DIR / "nodes.csv.gz", index=False)
    edges = pd.DataFrame([{"source": u, "target": v, **d} for u, v, d in b.G.edges(data=True)])
    edges.to_csv(OUT_DIR / "edges.csv.gz", index=False)
    logdir = OUT_DIR / "build_log"
    logdir.mkdir(exist_ok=True)
    for name, rows in b.log.items():
        pd.DataFrame(rows).to_csv(logdir / f"{name}.csv", index=False)
    summary = {
        "built_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "data_dir": str(DATA_DIR),
        "nodes": b.G.number_of_nodes(), "edges": b.G.number_of_edges(),
        "nodes_by_type": dict(Counter(d["type"] for _, d in b.G.nodes(data=True))),
        "edges_by_type": dict(Counter(d["type"] for *_, d in b.G.edges(data=True))),
        "alarm_days": {f"Kelmarsh_{n}": len(d) for n, d in alarm_days.items()},
        "log_counts": {k: len(v) for k, v in b.log.items()},
        "repeated_identical_inserts": {"nodes": b.repeat_node, "edges": b.repeat_edge},
    }
    (OUT_DIR / "build_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


# build: runs the loaders in dependency order and returns (builder, alarm days).
# build：按依赖顺序运行各加载步骤，返回 (构建器, 告警日)。
def build() -> GraphBuilder:
    b = GraphBuilder()
    load_turbines(b)
    load_signals_and_components(b)
    days = load_events(b)
    load_observations(b, days)
    return b, days


if __name__ == "__main__":
    b, days = build()
    print(json.dumps(export(b, days), indent=2))

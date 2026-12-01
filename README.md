# Kelmarsh Wind Farm Knowledge Graph — Task 1 (initial graph from structured data)

Author: Wu Haoyang. Course: Knowledge Engineering and Knowledge Management.

The graph connects 2021 Stop/Warning alarms, their codes and the 10-minute SCADA readings of
two turbines (Kelmarsh 1 and Kelmarsh 6), so that a maintenance analyst can ask which
measurements were recorded around an alarm and on which part of the turbine they were taken.

| What | Where |
|---|---|
| Task 1 report (English / Chinese / side by side) | `TASK1_REPORT.pdf`, `TASK1_REPORT_ZH.md`, `TASK1_REPORT_EN_ZH.pdf` |
| Code | `build.py`, `checks.py`, `queries.py` (+ `kg_common.py`) |
| Saved graph, checks, query results | `output/` |
| RDF version: ontology, SHACL shapes, SPARQL queries (section 4) | `rdf/`, `export_rdf.py`, `validate_shacl.py`, `sparql_queries.py`, `output/rdf/` |
| Tests | `tests/` (`python -m pytest -q`) |
| Report and manual-check tools (not needed to rebuild the graph) | `tools/` |
| Web front end for this graph (pages, query forms, evidence panel) | separate repository [kelmarsh-kg-web](https://github.com/y2947392676/kelmarsh-kg-web) |
| Submitted version | tag `task1-final` in this repository and in kelmarsh-kg-web; the web footer shows the commit and the SHA-256 of `output/rdf/kelmarsh_task1.nt.gz` it reads |

## Quick start (no raw data needed)

The saved graph export (`output/nodes.csv.gz`, `output/edges.csv.gz`) is in the repository, so the
queries run directly after cloning. On the first run the graph is rebuilt from the export
(about 10 s) and cached as `output/graph_task1.pkl`; the rebuilt graph is identical to the one
made by `build.py` (same nodes, edges and properties).

```bash
git clone https://github.com/y2947392676/kelmarsh-wind-farm-kg.git
cd kelmarsh-wind-farm-kg
pip install -r requirements.txt
python queries.py
python sparql_queries.py   # the same questions in SPARQL over the RDF version (section 4)
```

On Windows, run these commands in PowerShell, cmd or the Anaconda Prompt.

**What works without the raw data**

| Task | Without raw data | With raw data (section 1) |
|---|---|---|
| `python queries.py` (Q1–Q3, also with other parameters) | yes | yes |
| RDF version: `export_rdf.py`, `sparql_queries.py`, `validate_shacl.py`, `pytest` | yes | yes |
| Saved graph, checks and query results in `output/` | yes (already in the repository) | yes |
| Web front end ([kelmarsh-kg-web](https://github.com/y2947392676/kelmarsh-kg-web)) | yes, except the source-line panel | yes |
| `python build.py` (rebuild the graph from the source files) | no | yes |
| `python checks.py` (integrity checks, rebuild test, fact sample) | no | yes |
| Open a cited source line (e.g. Status file, line 842) | no | yes |

**If it does not run**

- `python` or `pip` is not found, or a module such as `pandas` is missing: the terminal is not using
  the Python that has the packages. Use the Anaconda Prompt, or call that Python directly, e.g.
  `D:\anaconda3\python.exe queries.py` and `D:\anaconda3\python.exe -m pip install -r requirements.txt`.
- `FileNotFoundError ... run python build.py first`: the folder `output/` with `nodes.csv.gz` and
  `edges.csv.gz` is missing; clone the repository again instead of copying single files.
- `build.py` or `checks.py` cannot find the Kelmarsh files: download the raw data (section 1).

## 1. Data and access

Kelmarsh wind farm data, v4 — Plumley, C., & Takeuchi, R. (2025), Zenodo,
https://doi.org/10.5281/zenodo.16807551, CC BY 4.0. The raw data are not stored in this repository.

1. Download `Kelmarsh_SCADA_2021_4456.zip` (467 MB; 1.2 GB unzipped, all six turbines) from
   https://zenodo.org/records/16807551 and unzip it to `raw_data/Kelmarsh_SCADA_2021_4456/`
   (the default location; not stored in git). Only the four files listed below (about 416 MB) are used.
2. Or point the scripts at another folder (set it in the same terminal before running the scripts):

```bash
$env:KELMARSH_DATA_DIR="C:\path\to\Kelmarsh_SCADA_2021_4456"   # Windows PowerShell
set KELMARSH_DATA_DIR=C:\path\to\Kelmarsh_SCADA_2021_4456      # Windows cmd
export KELMARSH_DATA_DIR=/path/to/Kelmarsh_SCADA_2021_4456     # macOS / Linux
```

Files used: `Turbine_Data_Kelmarsh_{1,6}_2021-01-01_-_2022-01-01_{228,233}.csv` and
`Status_Kelmarsh_{1,6}_2021-01-01_-_2022-01-01_{228,233}.csv`.
`data/manual_signal_component.csv` is the small hand-made starter table (13 rows) that links the
selected SCADA columns to components; every row states its justification.

## 2. Rebuild

```bash
pip install -r requirements.txt
python build.py     # ~20 s; writes output/graph_task1.pkl, nodes.csv.gz, edges.csv.gz, build_log/
python checks.py    # integrity checks, statistics, rebuild test, 50-fact source sample
python queries.py   # Q1-Q3, saved to output/results/
python export_rdf.py --verify   # RDF version (~30 s) + check that RDF -> graph gives the same graph
python validate_shacl.py        # SHACL validation of the whole RDF graph (~4 min)
python sparql_queries.py        # Q1-Q3 in SPARQL, saved to output/results/sparql/, compared with queries.py
python -m pytest -q             # tests (~30 s)
```

Single queries with other parameters:

```bash
python queries.py q1 --turbine 1 --day 2021-01-21 --component generator_bearing
python queries.py q2 --code 1700
python queries.py q3 --turbine 6 --event-start "2021-01-21 08:08:49"
python queries.py q3 --event-id event:Kelmarsh_6:L864   # choose one alarm when several start in the same second
```

## 3. Schema

| Node type | Stable id | Key properties | Source |
|---|---|---|---|
| Turbine | `turbine:Kelmarsh_6` | name, model, greenbyte_file_id | SCADA file header |
| Signal | `signal:drive_train_acceleration` | name, unit, scada_column | SCADA column header |
| Component | `component:gearbox` | name | manual starter table |
| EventCode | `code:1050` | code, message | Status file |
| Event | `event:Kelmarsh_6:L842` (file line) | start, end, duration, status | Status file |
| Observation | `obs:Kelmarsh_6:2021-02-05T08:30:00:drive_train_acceleration` | time, value | SCADA row |

| Relationship | From → To | Evidence |
|---|---|---|
| HAS_EVENT | Turbine → Event | Status row |
| HAS_CODE | Event → EventCode | Status row |
| HAS_OBSERVATION | Turbine → Observation | SCADA row |
| OF_SIGNAL | Observation → Signal | SCADA row + column |
| MEASURES_ON | Signal → Component | manual table (`evidence=manual`) |

Every node and edge stores `source_file` and `source_line` (1-based line in the original file).
`MEASURES_ON` means "the signal measures a quantity of that subsystem"; it does not claim where a
sensor is physically mounted.

**Node or property?**
- EventCode is a node because 547 events share 58 codes and the code's message is one fixed text per
  code; Task 2 will attach extracted components and conditions to the code once.
- Signal and Component are nodes because several observations share one signal, and several signals
  share one component (gearbox has four).
- Observation is a node because each value has its own time and source row.
- Units, timestamps, status, duration and values are properties because nothing else links to them.

**Ambiguous names.** "Generator bearing", "Rotor bearing" and the alarm text "gear bearing 1"
(code 1700) are separate entities; no Task 1 signal is linked to a gear bearing.

## 4. RDF version (W3C standards)

The graph is built with NetworkX (`build.py`) and also published as RDF, so that it can be
validated, queried and opened with standard tools (any SPARQL 1.1 store, e.g. Apache Jena or
GraphDB, can load `output/rdf/kelmarsh_task1.nt.gz` and `rdf/ontology.ttl`).

| File | Content |
|---|---|
| `rdf/ontology.ttl` | Ontology (OWL): 7 classes, relationships, properties, alignment to reused vocabularies |
| `rdf/shapes.ttl` | SHACL shapes: required properties, datatypes, allowed relationship targets, one source row per node |
| `rdf/queries/q1.rq`, `q2.rq`, `q2_counts.rq`, `q3.rq` | Q1–Q3 as complete SPARQL queries (example parameters in one `VALUES` line) |
| `rdf/queries/q3_events.rq`, `q3_window_events.rq` | Q3 helpers: alarms starting in the same second; alarms of the same turbine overlapping the Q3 window |
| `data/dataset_meta.json` | Time convention of the SCADA rows: UTC, 10 minutes, stamp = interval start (an assumption inferred from the data, tested in `checks.py`) |
| `output/rdf/kelmarsh_task1.nt.gz` | The graph as RDF (N-Triples, gzip): 3,001,601 triples, byte-identical on every export |
| `output/rdf/sample.ttl` | Readable Turtle extract: all nodes except observations, plus the 13 observations of Kelmarsh 6 SCADA line 5102 |

**Reused vocabularies** (W3C recommendations; the ontology states each alignment):

| Vocabulary | Used for |
|---|---|
| SOSA/SSN, https://www.w3.org/TR/vocab-ssn/ | Observation = `sosa:Observation` (time `sosa:resultTime`, value `sosa:hasSimpleResult`); Signal = `sosa:ObservableProperty`; OF_SIGNAL = `sosa:observedProperty`; HAS_OBSERVATION = inverse of `sosa:hasFeatureOfInterest`; MEASURES_ON is a sub-property of `ssn:isPropertyOf` |
| PROV-O, https://www.w3.org/TR/prov-o/ | Every node `prov:wasDerivedFrom` one `km:SourceRow` (`km:sourceFile`, `km:sourceLine`) |
| SKOS, https://www.w3.org/TR/skos-reference/ | Alarm codes are `skos:Concept`s of one code list; the message is `skos:prefLabel` |
| Dublin Core Terms | `dcterms:identifier` keeps the graph id, e.g. `code:1050` |

Own terms use the namespace `https://github.com/y2947392676/kelmarsh-wind-farm-kg/ontology#` (`km:`);
data IRIs are `.../id/<type>/<id>`, e.g. `.../id/event/Kelmarsh_6:L842`.

**Provenance of relationships.** A relationship comes from the same source row as the
Observation or Event it belongs to (HAS_OBSERVATION and OF_SIGNAL: the SCADA row; HAS_EVENT and
HAS_CODE: the Status row). `export_rdf.py` stops if any relationship breaks this rule. The 11
MEASURES_ON links come from the manual table and are reified (`rdf:Statement`) with their own source
row, `km:evidence "manual"` and `km:justification`. Task 2 will use the same pattern to mark facts
extracted from text and inferred facts.

**Checks of the RDF version** (results in `output/rdf/export_summary.json`,
`output/checks/shacl_report.md`, `output/results/sparql/results.md`):

- Lossless: parsing the RDF file again and rebuilding the graph gives the same 414,506 nodes and
  828,863 edges with the same properties (`export_rdf.py --verify`).
- SHACL: all 3,001,601 triples validated, 0 violations. Six further SPARQL checks
  (unique identifiers, reified links, types outside the schema, duplicate observations, events ending
  before they start): 0 problems.
- SPARQL vs NetworkX: Q1 (two examples), Q2 (codes 1050 and 1700) and Q3 (two examples, one with
  two alarms starting in the same second) return identical rows,
  values and source lines in both implementations.
- `tests/test_rdf.py` also shows that the checks find errors: a changed value, an unmapped
  property, a wrong source row, a status outside Stop/Warning and an event without a code are all
  detected.

Single SPARQL queries with other parameters (`--show-query` prints the query that was run):

```bash
python sparql_queries.py q1 --turbine 1 --day 2021-01-21 --component generator_bearing
python sparql_queries.py q2 --code 1700 --show-query
python sparql_queries.py q3 --turbine 6 --event-start "2021-01-21 08:08:49"
python sparql_queries.py q3 --event-id event:Kelmarsh_6:L864
```

## 5. Scope and handling of data problems

- Events: only `Stop` and `Warning` rows (Informational and Communication rows are counted in
  `output/build_log/rejected_records.csv` and not imported). One event per turbine starts in 2020 (still open
  in 2021) and is kept with `starts_in_scope=False`.
- Observations: all 144 ten-minute rows of every day on which a Stop/Warning event starts in 2021
  (109 days for Kelmarsh 1, 118 for Kelmarsh 6), 13 channels.
- Missing values: NaN readings create no Observation and are listed in
  `build_log/missing_values.csv` (11,065 slots).
- Duplicates: exact duplicate Stop/Warning rows and duplicate SCADA timestamps are skipped and
  logged (none occurred in the selected scope).
- Repeated imports: ids are deterministic. Re-adding the same record is ignored; re-adding an id
  with different values is logged as a conflict.
- Invalid records: edges with missing endpoints or disallowed types are rejected and logged.

## 6. Results (from `output/`)

- Graph size: 414,506 nodes and 828,863 edges. Detailed statistics are in `output/checks/check_report.md`.
- Checks:
  - 0 node problems, 0 edge problems, 0 cardinality violations.
  - Rebuilding from the raw files gives an identical graph.
  - Re-importing the Status files changes nothing.
- Fact sample: 50 facts (seed 42) were re-read from the cited source lines, and all 50 match.
  - Manual check: the author opened each cited cell of the original CSV files in Excel next to
    `output/checks/fact_verification_sample.csv` and recorded a verdict in `human_verdict`:
    50 of 50 correct (see report, Figure 2).
  - `output/checks/manual_check_jump_list.csv` lists the cell to open for each fact.
  - Re-running `checks.py` keeps the verdicts.
- Saved graph for submission: `output/nodes.csv.gz` and `output/edges.csv.gz` (all properties,
  including provenance). The 88 MB `output/graph_task1.pkl` is rebuilt by `build.py` and is not in git.
- Queries:
  - Q1: gearbox signals of Kelmarsh 6 on 2021-02-05. Path: Turbine → Observation → Signal → Component.
  - Q2: events of code 1050. Path: Turbine → Event → EventCode. Kelmarsh 6 has 10 Warning events, starting
    08:33:07 to 08:46:16; Kelmarsh 1 has none.
  - Q3: all 13 channels from 60 min before to 30 min after the Kelmarsh 6 alarm at 2021-02-05 08:33:07.
    The alarm falls in the row stamped 08:30 (line 5102, [08:30, 08:40) UTC under the interval-start
    assumption). The window overlaps 16 Stop/Warning alarms of Kelmarsh 6, 10 of them code 1050
    (`q3_window_events.rq`; order and overlap only, not cause).

## 7. Limitations

- Alarm and sensor readings are related in time only; the data contain no repairs or confirmed root
  causes, and all turbines share one model and owner.
- The data set does not state which end of the 10-minute interval a SCADA timestamp marks. Rows are
  read as [t, t + 10 min) UTC (`data/dataset_meta.json`). This is inferred from the data: of 137 Stop
  events with a running rotor, 118 already show the speed drop in the row stamped at the start of the
  stop's interval (`output/checks/check_report.md`).
- Signal ids are derived from SCADA column names. The signal-mapping CSV (manufacturer names,
  numeric ids) and the static turbine CSV (aliases such as KWF6 / SEN 93425) are not used in this build.
- Q1 depends on the manual starter table; automatic Signal→Component linking is Task 2.

## 8. Use of LLMs

Claude Code assisted with implementation and writing. ChatGPT and Codex assisted with review and revision.
The author defined the scope, selected the data and manually verified 50 sampled facts against the source files.
The graph and query results can be reproduced from the cited data and the manual mapping table without model calls.

<details>
<summary>Course reproducibility record</summary>

- **Tools and dates.** Claude Code with Claude Opus 5.5 (`claude-opus-5-5`) on 2026-11-15, 2026-11-16,
  2026-11-30 and 2026-12-01. On 2026-11-30 and 2026-12-01 it also wrote the English/Chinese code comments,
  a research note on comparable systems, the time-convention check (`data/dataset_meta.json`,
  `checks.py`) and the Q3 window-alarm query (`q3_window_events.rq`). ChatGPT/Codex assisted with review and revision on 2026-11-16 and 2026-11-30.
  Application versions and the ChatGPT/Codex model versions were not recorded in the project log.
  The tools used default settings.
- **Example prompts** (translated from Chinese). “This is my data: `Kelmarsh_SCADA_2021_4456.zip`.”
  “Don't write the Task 2 parts yet; write the Task 1 material first.”
- **Verification.** Rebuild and integrity checks ran against the source files. The query outputs were checked
  against Status line 842 and SCADA line 5102. The RDF export was checked by round-trip, SHACL validation
  and comparison of SPARQL and NetworkX results. The 50 manual verdicts are in
  [the fact sample](output/checks/fact_verification_sample.csv).

</details>

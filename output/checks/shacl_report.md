# SHACL validation of the RDF graph

Shapes: `rdf/shapes.ttl` (W3C SHACL Core, validated with pyshacl). Data: `output/rdf/kelmarsh_task1.nt.gz`, 3,001,601 triples, every triple validated once (context copies of turbines, signals and components not counted).

| Part | Triples validated | Conforms |
|---|---|---|
| all nodes except observations | 7,782 | yes |
| observations: 227 turbine-days | 2,993,819 | yes |

SHACL violations: **0** (details: `output/checks/shacl_report.ttl`)

## Checks outside SHACL Core (SPARQL over the whole graph)

| Check | Problems |
|---|---|
| identifier used by more than one node | 0 |
| MEASURES_ON link without its reified source statement | 0 |
| reified statement whose link is not in the graph | 0 |
| data node with a type outside the schema | 0 |
| two observations for the same turbine, signal and time | 0 |
| event that ends before it starts | 0 |

Run time 191 s.
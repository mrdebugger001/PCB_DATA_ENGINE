# PCB_DATA_ENGINE

Modular, reproducible electronic-design dataset engineering system for Autonomous PCB Design AI.

## Independent Datasets
1. **Component Intelligence** (`data/datasets/components/`) — Verified electronic components, electrical/physical specs, KiCad symbol/footprint references, and pin-role mappings.
2. **Schematic and Circuit** (`data/datasets/schematics/` & `data/datasets/circuit_generation/`) — Normalized schematics, netlists, SKiDL scripts, and canonical `CircuitIR`.
3. **PCB Layout and Routing** (`data/datasets/pcb_layout/`) — Footprints, placement, tracks, vias, layers, and design rules in mm.
4. **Analog and SPICE** (`data/datasets/analog/`) — Analog topologies and ngspice simulation metadata/results.
5. **Error and Repair** (`data/datasets/repair/`) — Controlled fault injections, ERC/DRC/graph error reports, and verified repairs.
6. **Natural Language Annotations** (`data/datasets/annotations/`) — Grounded circuit requirements, prompts, and auditable engineering explanations.
7. **Evaluation Collection** (`data/datasets/evaluation/`) — Independent, sealed, verified benchmark projects.

## Setup
```powershell
python -m uv sync --extra dev
```

## CLI
```powershell
.venv\Scripts\python.exe -m src.cli.main --help
```

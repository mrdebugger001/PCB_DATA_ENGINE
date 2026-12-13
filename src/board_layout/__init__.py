"""BCX-08: Zone-based PCB placement, collision-free routing, and manufacturing export."""

from src.board_layout.placement_routing import (
    KICAD_FP_DIR,
    compute_ipc2221_trace_width_mm,
    export_manufacturing_outputs,
    generate_board_pcb,
)

__all__ = [
    "KICAD_FP_DIR",
    "compute_ipc2221_trace_width_mm",
    "export_manufacturing_outputs",
    "generate_board_pcb",
]

"""BCX-10: Controlled lineage-preserving synthetic board and fault-repair pair generator."""

from src.board_synthetic.generator import (
    generate_board_fault_repair_pairs,
    generate_expanded_board_corpus,
    generate_synthetic_board_variations,
)

__all__ = [
    "generate_board_fault_repair_pairs",
    "generate_expanded_board_corpus",
    "generate_synthetic_board_variations",
]

"""Tracing garbage collector for the MutyX managed runtime.

Algorithm: **mark & sweep**.

1. Mark — starting from every root (VM operand stack, frame locals, constant
   pool) walk ``HeapObject.children()`` and set ``marked``.
2. Sweep — :meth:`runtime.memory.Heap.sweep` drops unmarked objects and resets
   the mark bits of the survivors.

The marking function is generic over ``children()``: Text has no children,
while ``ListObject`` and ``StructObject`` return their heap-valued elements and
fields.  Cycles such as ``struct → list → struct`` are therefore reclaimed when
they become unreachable, and preserved as a unit while reachable.

This is a *stop-the-world* collector.  It runs synchronously at safe points
(heap threshold or an explicit ``core.gc()`` call), which is acceptable for a
0.3 runtime and documented in docs/vm.md as a possible future improvement.
"""

from __future__ import annotations

from typing import Iterable

from .memory import Heap, HeapObject


class TracingCollector:
    """Mark & sweep collector bound to one heap."""

    def __init__(self) -> None:
        self.last_freed = 0
        self.last_roots = 0

    def collect(self, heap: Heap, roots: Iterable[object]) -> int:
        """Mark everything reachable from *roots*; sweep the rest."""
        self.last_freed = 0
        self.last_roots = 0
        for root in roots:
            self.last_roots += 1
            self._mark(root)
        self.last_freed = heap.sweep()
        return self.last_freed

    def _mark(self, value: object) -> None:
        if not isinstance(value, HeapObject):
            return
        worklist: list[HeapObject] = [value]
        while worklist:
            obj = worklist.pop()
            if obj.marked:
                continue
            obj.marked = True
            for child in obj.children():
                if isinstance(child, HeapObject) and not child.marked:
                    worklist.append(child)

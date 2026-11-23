"""MutyX managed memory.

MutyX values are divided in two groups:

* **Immediate values** — ``Number`` (int64), ``Decimal`` (float64) and
  ``Boolean`` live directly on the VM stack.  They never allocate.
* **Heap values** — ``Text`` values are immutable :class:`TextObject`
  instances allocated on the :class:`Heap`.  Every operation that creates Text
  (concatenation, builtins such as ``text.upper``) allocates a new object.

Allocation is accounted in bytes.  When the accounted size reaches
``gc_threshold`` the heap calls its collector *before* allocating the next
object (a safe point: the new object is not yet reachable and no live operand
is mid-use), which lets the tracing collector reclaim everything unreachable
from the VM roots.

MutyX 0.3 adds two more heap values, both containers with child references:

* :class:`ListObject` — a typed, mutable list (``Number[]``, ``Text[]`` ...).
* :class:`StructObject` — an instance of a declared structure with one slot
  per field.  Fields hold stack values or heap references.

:meth:`HeapObject.children` is the hook the tracing collector uses, so lists
holding structures and structures holding lists form cycles the mark & sweep
pass reclaims as a unit.  Accounting uses the size recorded at allocation;
list growth is not re-charged (a documented approximation).
"""

from __future__ import annotations

from typing import Callable, Iterable

#: Fixed overhead charged per heap object (bookkeeping estimate).
OBJECT_OVERHEAD = 32


class HeapObject:
    """Base class for every value that lives on the MutyX heap."""

    __slots__ = ("marked", "_size")

    def __init__(self) -> None:
        self.marked = False
        self._size = OBJECT_OVERHEAD

    def children(self) -> Iterable["HeapObject"]:
        """Referenced heap objects (empty for Text)."""
        return ()

    def size_bytes(self) -> int:  # pragma: no cover - overridden
        return OBJECT_OVERHEAD

    def describe(self) -> str:  # pragma: no cover - debugging aid
        return type(self).__name__


class TextObject(HeapObject):
    """An immutable Text value."""

    __slots__ = ("value",)

    def __init__(self, value: str) -> None:
        super().__init__()
        self.value = value

    def size_bytes(self) -> int:
        # 2 bytes per character approximates UTF-16 storage plus overhead.
        return OBJECT_OVERHEAD + 2 * len(self.value)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"TextObject({self.value!r})"


class ListObject(HeapObject):
    """A mutable list of MutyX values."""

    __slots__ = ("items",)

    def __init__(self, items) -> None:
        super().__init__()
        self.items = list(items)

    def children(self):
        return [item for item in self.items if isinstance(item, HeapObject)]

    def size_bytes(self) -> int:
        return OBJECT_OVERHEAD + 8 * len(self.items)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"ListObject({self.items!r})"


class StructObject(HeapObject):
    """An instance of a declared MutyX structure."""

    __slots__ = ("type_name", "fields")

    def __init__(self, type_name: str, fields) -> None:
        super().__init__()
        self.type_name = type_name
        self.fields = list(fields)

    def children(self):
        return [field for field in self.fields if isinstance(field, HeapObject)]

    def size_bytes(self) -> int:
        return OBJECT_OVERHEAD + 8 * len(self.fields)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"StructObject({self.type_name}, {self.fields!r})"


class Heap:
    """Tracks every live heap object and triggers collection by threshold."""

    def __init__(self, gc_threshold: int = 64 * 1024) -> None:
        if gc_threshold <= 0:
            raise ValueError("gc_threshold must be positive")
        self.gc_threshold = gc_threshold
        self.objects: list[HeapObject] = []
        self.bytes_allocated = 0
        self.total_allocations = 0
        self.freed_total = 0
        self.collections = 0
        self._collector: Callable[["Heap"], object] | None = None

    # -- configuration -------------------------------------------------
    def set_collector(self, collector: Callable[["Heap"], object] | None) -> None:
        self._collector = collector

    # -- allocation ----------------------------------------------------
    def maybe_collect(self) -> None:
        """Collect when the threshold is reached, before the next allocation."""
        if self._collector is not None and self.bytes_allocated >= self.gc_threshold:
            self._collector(self)

    def track(self, obj: HeapObject) -> HeapObject:
        obj._size = obj.size_bytes()
        self.objects.append(obj)
        self.bytes_allocated += obj._size
        self.total_allocations += 1
        return obj

    def alloc_text(self, value: str) -> TextObject:
        self.maybe_collect()
        if not isinstance(value, str):  # pragma: no cover - internal invariant
            raise TypeError("Text values must be Python str")
        return self.track(TextObject(value))  # type: ignore[return-value]

    def alloc_list(self, items) -> ListObject:
        self.maybe_collect()
        return self.track(ListObject(items))  # type: ignore[return-value]

    def alloc_struct(self, type_name: str, fields) -> StructObject:
        self.maybe_collect()
        return self.track(StructObject(type_name, fields))  # type: ignore[return-value]

    # -- collection ----------------------------------------------------
    def sweep(self) -> int:
        """Free unmarked objects; return how many were freed."""
        survivors: list[HeapObject] = []
        freed = 0
        for obj in self.objects:
            if obj.marked:
                obj.marked = False
                survivors.append(obj)
            else:
                freed += 1
                self.freed_total += 1
                self.bytes_allocated -= obj._size
        self.objects = survivors
        if self.bytes_allocated < 0:  # pragma: no cover - accounting guard
            self.bytes_allocated = 0
        return freed

    # -- introspection -------------------------------------------------
    def stats(self) -> dict:
        return {
            "objects": len(self.objects),
            "bytes": self.bytes_allocated,
            "total_allocations": self.total_allocations,
            "freed": self.freed_total,
            "collections": self.collections,
            "threshold": self.gc_threshold,
        }

    def describe(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"Heap(objects={len(self.objects)}, bytes={self.bytes_allocated}, "
            f"allocations={self.total_allocations}, collections={self.collections})"
        )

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
    """An immutable Text value: a leaf string or a lazily flattened rope.

    ``Text + Text`` used to copy both operands, so a loop that appends to a
    Text copied the whole prefix on every iteration (O(n^2) for n characters:
    200 000 appends took ~4.6 s).  Concatenation now builds a rope node in
    O(1), ``length`` is O(1), and :attr:`value` flattens the tree once on
    first read and caches the result.  The language still sees immutable
    Text values; only the runtime representation changed.
    """

    __slots__ = ("_value", "_left", "_right", "length")

    def __init__(self, value: str) -> None:
        super().__init__()
        self._value: str | None = value
        self._left: TextObject | None = None
        self._right: TextObject | None = None
        self.length = len(value)

    @classmethod
    def concat(cls, left: "TextObject", right: "TextObject") -> "TextObject":
        """Join two Texts in O(1), without copying either one."""
        node = object.__new__(cls)
        HeapObject.__init__(node)
        node._value = None
        node._left = left
        node._right = right
        node.length = left.length + right.length
        return node

    @property
    def value(self) -> str:
        """The characters of this Text, flattened once and then cached."""
        if self._value is None:
            parts: list[str] = []
            pending = [self]
            while pending:
                node = pending.pop()
                if node._value is not None:
                    parts.append(node._value)
                else:
                    # Right first so the left-most leaf is popped first.
                    pending.append(node._right)
                    pending.append(node._left)
            self._value = "".join(parts)
            self._left = None
            self._right = None
        return self._value

    def children(self) -> Iterable["HeapObject"]:
        if self._left is None:
            return ()
        return (self._left, self._right)

    def size_bytes(self) -> int:
        # 2 bytes per character approximates UTF-16 storage plus overhead.
        # A rope node owns no characters of its own; its leaves are charged.
        if self._value is None:
            return OBJECT_OVERHEAD
        return OBJECT_OVERHEAD + 2 * len(self._value)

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
        # Bytes that may still be allocated before the next collection.  This
        # is a budget, not a live-size cap: triggering on live bytes would run
        # the collector on *every* allocation once the live heap passed the
        # threshold, which made a program holding a large Text quadratic.
        self._budget = gc_threshold
        self.total_allocations = 0
        self.freed_total = 0
        self.collections = 0
        self._collector: Callable[["Heap"], object] | None = None

    # -- configuration -------------------------------------------------
    def set_collector(self, collector: Callable[["Heap"], object] | None) -> None:
        self._collector = collector

    # -- allocation ----------------------------------------------------
    def maybe_collect(self) -> None:
        """Collect once the allocation budget is spent, before allocating."""
        if self._collector is not None and self._budget <= 0:
            try:
                self._collector(self)
            finally:
                self.after_collection()

    def after_collection(self) -> None:
        """Give the next cycle a budget proportional to what stayed live.

        Doubling the live size keeps collection cost amortised O(1) per byte
        allocated: a growing heap is not rescanned once per small allocation.
        """
        self._budget = max(self.gc_threshold, self.bytes_allocated * 2)

    def track(self, obj: HeapObject) -> HeapObject:
        obj._size = obj.size_bytes()
        self.objects.append(obj)
        self.bytes_allocated += obj._size
        self._budget -= obj._size
        self.total_allocations += 1
        return obj

    def alloc_text(self, value: str) -> TextObject:
        self.maybe_collect()
        if not isinstance(value, str):  # pragma: no cover - internal invariant
            raise TypeError("Text values must be Python str")
        return self.track(TextObject(value))  # type: ignore[return-value]

    def concat_text(self, left: TextObject, right: TextObject) -> TextObject:
        """Allocate the O(1) concatenation of two Texts.

        The caller must keep *left* and *right* reachable (the VM leaves them
        on its operand stack) because ``maybe_collect`` can run here, before
        the new node that links them is reachable from any root.
        """
        self.maybe_collect()
        return self.track(TextObject.concat(left, right))  # type: ignore[return-value]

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

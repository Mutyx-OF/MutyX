"""Minimal textual LLVM IR builder.

The MutyX LLVM back end emits LLVM IR *text* rather than using a Python
binding to LLVM.  Text keeps the compiler free of native dependencies, makes
the generated code readable with ``mutyx llvm ir``, and lets any LLVM
toolchain (clang, or llc) consume the result.

Only the subset MutyX needs is modelled: modules, string globals, external
declarations, functions with basic blocks, and SSA temporaries.
"""

from __future__ import annotations

class IRError(Exception):
    """Internal error: the builder was driven into an invalid state."""


class Block:
    def __init__(self, label: str) -> None:
        self.label = label
        self.lines: list[str] = []
        self.terminated = False

    def emit(self, text: str) -> None:
        if self.terminated:
            raise IRError(
                f"instruction emitted after a terminator in block '{self.label}'"
            )
        self.lines.append("  " + text)

    def comment(self, text: str) -> None:
        if self.terminated:
            raise IRError(f"comment after a terminator in block '{self.label}'")
        self.lines.append("  ; " + text)

    def terminate(self, text: str) -> None:
        if self.terminated:
            raise IRError(f"block '{self.label}' already has a terminator")
        self.lines.append("  " + text)
        self.terminated = True

    def render(self) -> str:
        body = "\n".join(self.lines)
        if not body:
            raise IRError(f"block '{self.label}' has no instructions")
        return f"{self.label}:\n{body}"


class Function:
    def __init__(
        self,
        name: str,
        return_type: str,
        parameters: list[tuple[str, str]],
    ) -> None:
        self.name = name
        self.return_type = return_type
        self.parameters = parameters
        self.counter = 0
        self.blocks: list[Block] = []
        self.entry = Block("entry")
        self.blocks.append(self.entry)
        self.current = self.entry

    # -- names ---------------------------------------------------------
    def temp(self) -> str:
        self.counter += 1
        return f"%t{self.counter}"

    def new_block(self, hint: str = "bb") -> Block:
        self.counter += 1
        block = Block(f"{hint}{self.counter}")
        self.blocks.append(block)
        return block

    # -- emission ------------------------------------------------------
    def emit(self, text: str) -> None:
        self.current.emit(text)

    def comment(self, text: str) -> None:
        self.current.comment(text)

    def terminate(self, text: str) -> None:
        self.current.terminate(text)

    def start(self, block: Block) -> None:
        self.current = block

    def ensure_block(self) -> None:
        """Open a fresh (unreachable) block after a terminator."""
        if self.current.terminated:
            self.start(self.new_block("dead"))

    @property
    def terminated(self) -> bool:
        return self.current.terminated

    # -- rendering -----------------------------------------------------
    def render(self) -> str:
        params = ", ".join(f"{ty} {name}" for ty, name in self.parameters)
        lines = [f"define {self.return_type} @{self.name}({params}) {{"]
        for block in self.blocks:
            lines.append(block.render())
        lines.append("}")
        return "\n".join(lines)


class Module:
    """An LLVM IR module: globals, declarations and function definitions."""

    def __init__(self, source_name: str, triple: str) -> None:
        self.source_name = source_name
        self.triple = triple
        self.strings: list[tuple[str, bytes]] = []
        self._string_indices: dict[bytes, str] = {}
        self.declarations: list[tuple[str, str, list[str]]] = []
        self._declared: set[str] = set()
        self.functions: list[Function] = []
        self.comments: list[str] = []

    # -- symbols -------------------------------------------------------
    def string_constant(self, text: str) -> str:
        # The freestanding runtime stores Text as a C-compatible UTF-8 string.
        # Modified UTF-8 keeps U+0000 inside that representation; text helpers
        # decode C0 80 back to the original code point.
        data = text.encode("utf-8").replace(b"\x00", b"\xC0\x80")
        existing = self._string_indices.get(data)
        if existing is not None:
            return existing
        name = f"@.str{len(self.strings)}"
        self.strings.append((name, data))
        self._string_indices[data] = name
        return name

    def declare(self, return_type: str, name: str, parameters: list[str]) -> None:
        if name in self._declared:
            return
        self._declared.add(name)
        self.declarations.append((return_type, name, parameters))

    def function(
        self, name: str, return_type: str, parameters: list[tuple[str, str]]
    ) -> Function:
        fn = Function(name, return_type, parameters)
        self.functions.append(fn)
        return fn

    # -- rendering -----------------------------------------------------
    @staticmethod
    def _escape(data: bytes) -> str:
        out: list[str] = []
        for byte in data:
            if byte == 0x22:
                out.append("\\22")
            elif byte == 0x5C:
                out.append("\\5C")
            elif 0x20 <= byte < 0x7F:
                out.append(chr(byte))
            else:
                out.append(f"\\{byte:02X}")
        return "".join(out)

    def render(self) -> str:
        lines = [
            f"; MutyX LLVM module for {self.source_name}",
            "; Generated by the MutyX LLVM back end - do not edit by hand.",
            f'source_filename = "{self.source_name}"',
            f'target triple = "{self.triple}"',
            "",
        ]
        lines.extend(self.comments)
        if self.comments:
            lines.append("")
        for name, data in self.strings:
            payload = self._escape(data + b"\x00")
            lines.append(
                f"{name} = private unnamed_addr constant "
                f"[{len(data) + 1} x i8] c\"{payload}\", align 1"
            )
        if self.strings:
            lines.append("")
        for return_type, name, parameters in self.declarations:
            params = ", ".join(parameters)
            lines.append(f"declare {return_type} @{name}({params})")
        if self.declarations:
            lines.append("")
        for fn in self.functions:
            lines.append(fn.render())
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

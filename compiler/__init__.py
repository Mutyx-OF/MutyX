"""MutyX compiler package.

The compiler is a pure-Python front end that turns ``.mtyx`` source into
MutyX bytecode (``.mtyxc``).  It is *not* a Python transpiler: no MutyX
program is ever executed as Python code.

Pipeline (see docs/architecture.md):

    source loader -> lexer -> parser -> AST -> semantic analyser
    -> type checker -> IR -> bytecode generator -> .mtyxc file
"""

COMPILER_NAME = "MutyX Compiler"
COMPILER_VERSION = "0.3.0"

__all__ = ["COMPILER_NAME", "COMPILER_VERSION"]

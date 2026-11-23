"""The MutyX runtime package.

Contents
--------
``instructions``
    The instruction set shared by the compiler and the VM.
``loader``
    Bytecode loading and validation for ``.mtyxc`` files.
``memory`` / ``garbage_collector`` (MutyX 0.3)
    Heap objects and the tracing collector.
``vm``
    The stack-based MutyX virtual machine.
``runtime_errors``
    Structured MutyX runtime diagnostics.
"""

RUNTIME_NAME = "MutyX Runtime"
RUNTIME_VERSION = (1, 0)

__all__ = ["RUNTIME_NAME", "RUNTIME_VERSION"]

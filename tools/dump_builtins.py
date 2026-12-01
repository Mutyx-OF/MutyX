"""Generate ``bootstrap/builtins.mtyx`` from the standard-library registry.

The semantic analyser's single source of truth for builtin signatures is
``stdlib/registry.py``.  The MutyX port needs the same table, so it is emitted
rather than hand-copied:

    python3 tools/dump_builtins.py > bootstrap/builtins.mtyx

Run it again after adding or changing a builtin; ``tests/test_semantic_port.py``
compares the generated table against the registry, so a stale file fails.
"""

from __future__ import annotations

import sys

sys.path.insert(0, ".")

import stdlib  # noqa: F401  (importing registers every module)
from stdlib import registry

HEADER = '''# ---------------------------------------------------------------------
#  bootstrap/builtins.mtyx - the standard library signature table
# ---------------------------------------------------------------------
#  GENERATED from stdlib/registry.py (the semantic analyser's single source of
#  truth) by tools/dump_builtins.py; do not edit by hand.  Regenerate after
#  adding or changing a builtin:
#
#      python3 tools/dump_builtins.py > bootstrap/builtins.mtyx
#
#  Parameters are separated by ';' because MutyX has no list of lists and a
#  signature is only ever read, never indexed per element at runtime.
# ---------------------------------------------------------------------

include collections

structure BuiltinSpec {
    module: Text,
    name: Text,
    params: Text,
    returns: Text
}

task builtin_specs() -> BuiltinSpec[] {
    entity table: BuiltinSpec[] = []
'''


def main() -> None:
    lines = [HEADER]
    count = 0
    for module in registry.available_modules():
        for name in registry.module_functions(module):
            function = registry.get_builtin(f"{module}.{name}")
            params = ";".join(function.params)
            lines.append(
                f'    collections.push(table, BuiltinSpec("{module}", "{name}", '
                f'"{params}", "{function.returns}"))\n'
            )
            count += 1
    lines.append("    return table\n}\n")
    sys.stdout.write("".join(lines))
    print(f"# {count} builtins", file=sys.stderr)


if __name__ == "__main__":
    main()

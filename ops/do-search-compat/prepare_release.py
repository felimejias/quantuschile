#!/usr/bin/env python3
"""Prepare the same search handler in portals with different app.py histories."""

import argparse
import ast
from pathlib import Path


def prepare(portal, stage):
    old = (portal / "app.py").read_text()
    tree = ast.parse(old)
    legacy = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "do_buscador"]
    register = [node for node in tree.body if isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
                and node.value.func.id == "register_do_search"]
    if len(legacy) + len(register) != 1:
        raise ValueError("The active app does not have one known search registration")
    if legacy:
        first = min(node.lineno for node in legacy[0].decorator_list) - 1
        last = legacy[0].end_lineno
        lines = old.splitlines(keepends=True)
        if '"/do/buscador"' not in "".join(lines[first:last]):
            raise ValueError("Legacy route does not match the expected path")
        candidate = "".join(lines[:first] + lines[last:])
        marker = 'if __name__ == "__main__":'
        if candidate.count(marker) != 1:
            raise ValueError("Cannot locate the portal start block")
        candidate = candidate.replace(marker, 'from do_search_route import register_do_search\n'
                                      'register_do_search(app)\n\n\n' + marker)
        ast.parse(candidate)
    else:
        candidate = old
    radar = (portal / "templates/vigilancia_do.html").read_text()
    if radar.count("</body>") != 1 or 'id="pre-rut"' not in radar or "do-search-radar.js" in radar:
        raise ValueError("Unrecognized Radar landing page")
    updated_radar = radar.replace("</body>", '''
  <script src="{{ url_for('static', filename='do-search-radar.js') }}?v=2" defer></script>
</body>''')
    (stage / "app.py.candidate").write_text(candidate)
    (stage / "vigilancia_do.html.candidate").write_text(updated_radar)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("portal", type=Path)
    parser.add_argument("stage", type=Path)
    args = parser.parse_args()
    prepare(args.portal, args.stage)

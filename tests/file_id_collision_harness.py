"""#4854 experiment: score candidate ID-collision fixes on one labeled corpus.

Run: .venv/bin/python tests/file_id_collision_harness.py [--json out.json]

Each fixture states facts that must hold in the extracted graph. A candidate
strategy is scored on the same facts, so the comparison is about behaviour, not
about how plausible the patch looks.
"""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path

from graphify.build import build
from graphify.extract import extract
from graphify.extractors import id_exp4854 as policy

FIXTURES = [
    {
        "name": "js_class",
        "files": {"a.js": "class Js { run() { return 1; } }\n"},
        "nodes": [("a.js", "a.js"), ("Js", "a.js"), (".run()", "a.js")],
        "edges": [
            (("a.js", "a.js"), "contains", ("Js", "a.js")),
            (("Js", "a.js"), "method", (".run()", "a.js")),
        ],
        "build": ["a.js", "Js"],
    },
    {
        "name": "js_export_class",
        "files": {"a.js": "export class Js { run() { return 1; } }\n"},
        "nodes": [("a.js", "a.js"), ("Js", "a.js"), (".run()", "a.js")],
        "edges": [
            (("a.js", "a.js"), "contains", ("Js", "a.js")),
            (("Js", "a.js"), "method", (".run()", "a.js")),
        ],
        "build": ["a.js", "Js"],
    },
    {
        "name": "js_func_decl",
        "files": {"a.js": "function js() { return 1; }\n"},
        "nodes": [("a.js", "a.js"), ("js()", "a.js")],
        "edges": [(("a.js", "a.js"), "contains", ("js()", "a.js"))],
    },
    {
        "name": "js_const",
        "files": {"a.js": "export const Js = 1;\n"},
        "nodes": [("a.js", "a.js"), ("Js", "a.js")],
        "edges": [(("a.js", "a.js"), "contains", ("Js", "a.js"))],
    },
    {
        "name": "js_arrow_const",
        "files": {"a.js": "const js = () => 1;\n"},
        "nodes": [("a.js", "a.js"), ("js()", "a.js")],
        "edges": [(("a.js", "a.js"), "contains", ("js()", "a.js"))],
    },
    {
        "name": "ts_class",
        "files": {"a.ts": "class Ts { run() { return 1; } }\n"},
        "nodes": [("a.ts", "a.ts"), ("Ts", "a.ts"), (".run()", "a.ts")],
        "edges": [
            (("a.ts", "a.ts"), "contains", ("Ts", "a.ts")),
            (("Ts", "a.ts"), "method", (".run()", "a.ts")),
        ],
    },
    {
        "name": "py_class",
        "files": {"m.py": "class Py:\n    def run(self):\n        return 1\n"},
        "nodes": [("m.py", "m.py"), ("Py", "m.py"), (".run()", "m.py")],
        "edges": [
            (("m.py", "m.py"), "contains", ("Py", "m.py")),
            (("Py", "m.py"), "method", (".run()", "m.py")),
        ],
    },
    {
        "name": "java_class",
        "files": {"Foo.java": "class Java { void run() {} }\n"},
        "nodes": [("Foo.java", "Foo.java"), ("Java", "Foo.java"), (".run()", "Foo.java")],
        "edges": [
            (("Foo.java", "Foo.java"), "contains", ("Java", "Foo.java")),
            (("Java", "Foo.java"), "method", (".run()", "Foo.java")),
        ],
    },
    {
        "name": "php_class",
        "files": {"x.php": "<?php class Php { function run() {} }\n"},
        "nodes": [("x.php", "x.php"), ("Php", "x.php"), (".run()", "x.php")],
        "edges": [
            (("x.php", "x.php"), "contains", ("Php", "x.php")),
            (("Php", "x.php"), "method", (".run()", "x.php")),
        ],
    },
    {
        "name": "rb_class",
        "files": {"x.rb": "class Rb\n  def run; 1; end\nend\n"},
        "nodes": [("x.rb", "x.rb"), ("Rb", "x.rb"), (".run()", "x.rb")],
        "edges": [
            (("x.rb", "x.rb"), "contains", ("Rb", "x.rb")),
            (("Rb", "x.rb"), "method", (".run()", "x.rb")),
        ],
    },
    {
        "name": "cpp_header_class",
        "files": {"a.h": "class H { public: void run(); };\n"},
        "nodes": [("a.h", "a.h"), ("H", "a.h"), (".run()", "a.h")],
        "edges": [
            (("a.h", "a.h"), "contains", ("H", "a.h")),
            (("H", "a.h"), "method", (".run()", "a.h")),
        ],
    },
    {
        "name": "control_notjs",
        "files": {"a.js": "class NotJs { run() { return 1; } }\n"},
        "nodes": [("a.js", "a.js"), ("NotJs", "a.js"), (".run()", "a.js")],
        "edges": [
            (("a.js", "a.js"), "contains", ("NotJs", "a.js")),
            (("NotJs", "a.js"), "method", (".run()", "a.js")),
        ],
    },
    {
        "name": "intra_file_inherits",
        "files": {"a.js": "class Js {}\nclass Other extends Js {}\n"},
        "nodes": [("a.js", "a.js"), ("Js", "a.js"), ("Other", "a.js")],
        "edges": [
            (("a.js", "a.js"), "contains", ("Js", "a.js")),
            (("a.js", "a.js"), "contains", ("Other", "a.js")),
            (("Other", "a.js"), "inherits", ("Js", "a.js")),
        ],
    },
    {
        "name": "ts_decorator_ref",
        "files": {"a.ts": "class Ts {}\n@Ts class Other {}\n"},
        "nodes": [("a.ts", "a.ts"), ("Ts", "a.ts"), ("Other", "a.ts")],
        "edges": [
            (("a.ts", "a.ts"), "contains", ("Ts", "a.ts")),
            (("a.ts", "a.ts"), "contains", ("Other", "a.ts")),
            (("Other", "a.ts"), "references", ("Ts", "a.ts")),
        ],
    },
    {
        "name": "cross_file_use",
        "files": {
            "a.js": "export class Js { run() { return 1; } }\n",
            "main.js": 'import { Js } from "./a.js";\nnew Js().run();\n',
        },
        "nodes": [("a.js", "a.js"), ("Js", "a.js"), (".run()", "a.js"), ("main.js", "main.js")],
        "edges": [
            (("a.js", "a.js"), "contains", ("Js", "a.js")),
            (("Js", "a.js"), "method", (".run()", "a.js")),
            (("main.js", "main.js"), "imports", ("Js", "a.js")),
        ],
        "build": ["a.js", "Js", "main.js"],
    },
    {
        "name": "adversarial_kind_salt",
        "files": {"a.js": "class Js {}\nclass Js_type {}\n"},
        "nodes": [("a.js", "a.js"), ("Js", "a.js"), ("Js_type", "a.js")],
        "edges": [
            (("a.js", "a.js"), "contains", ("Js", "a.js")),
            (("a.js", "a.js"), "contains", ("Js_type", "a.js")),
        ],
    },
    {
        "name": "empty_name_const",
        "files": {"a.js": "const $ = 1;\n"},
        # #1899: names that normalize to nothing carry no graph signal and are
        # skipped; the fix must not start minting them.
        "nodes": [("a.js", "a.js")],
        "exact_labels": True,
    },
    {
        "name": "empty_name_arrow",
        "files": {"a.js": "const $ = () => 1;\n"},
        "nodes": [("a.js", "a.js")],
        "exact_labels": True,
    },
]

CACHE_PARITY = {"js_class", "cross_file_use"}


def _run(root: Path, files: dict[str, str], cache_root: Path, parallel: bool = False) -> dict:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    paths = sorted(p for p in root.rglob("*") if p.is_file())
    with contextlib.redirect_stdout(io.StringIO()):
        return extract(paths, cache_root=cache_root, root=root, parallel=parallel)


def _index(result: dict):
    by_id: dict[str, list[tuple[str, str]]] = {}
    for node in result["nodes"]:
        by_id.setdefault(node["id"], []).append(
            (node.get("label", ""), node.get("source_file", ""))
        )
    edge_facts = set()
    ambiguous = False
    for edge in result["edges"]:
        src = by_id.get(edge["source"], [])
        tgt = by_id.get(edge["target"], [])
        if len(src) != 1 or len(tgt) != 1:
            ambiguous = True
            continue
        edge_facts.add((src[0], edge["relation"], tgt[0]))
    return by_id, edge_facts, ambiguous


def score_fixture(fixture: dict, workdir: Path) -> list[str]:
    root = workdir / "corpus"
    shutil.rmtree(workdir, ignore_errors=True)
    root.mkdir(parents=True)
    result = _run(root, fixture["files"], workdir / "cache")
    by_id, edge_facts, ambiguous = _index(result)
    labels = {fact for facts in by_id.values() for fact in facts}
    failures: list[str] = []

    for fact in fixture["nodes"]:
        if fact not in labels:
            failures.append(f"missing node {fact}")
    for src, rel, tgt in fixture.get("edges", []):
        if (src, rel, tgt) not in edge_facts:
            failures.append(f"missing edge {src[0]} -{rel}-> {tgt[0]}")
    if ambiguous:
        failures.append("edge endpoint resolves to 0 or >1 nodes")

    if fixture.get("exact_labels"):
        extra = {label for label, _ in labels if label != "a.js"}
        if extra:
            failures.append(f"unexpected nodes {sorted(extra)}")

    ids = [node["id"] for node in result["nodes"]]
    dups = sorted({i for i in ids if ids.count(i) > 1})
    if dups:
        failures.append(f"duplicate ids {dups}")
    self_edges = [
        e for e in result["edges"]
        if e["source"] == e["target"] and e["relation"] == "contains"
    ]
    if self_edges:
        failures.append("self-contains edge")

    if fixture.get("build"):
        built = {d.get("label") for _, d in build([result]).nodes(data=True)}
        for label in fixture["build"]:
            if label not in built:
                failures.append(f"build dropped {label!r}")

    if fixture["name"] in CACHE_PARITY:
        again = _run(root, {}, workdir / "cache")
        if result["nodes"] != again["nodes"] or result["edges"] != again["edges"]:
            failures.append("cache-hit output differs from a fresh run")

    return failures


def run_all() -> dict:
    base = Path(tempfile.mkdtemp(prefix="gf4854-exp-"))
    report: dict[str, dict] = {}
    try:
        for mode in policy.CONFIGS:
            policy.set_mode(mode)
            rows = {}
            for fixture in FIXTURES:
                failures = score_fixture(fixture, base / f"{mode}-{fixture['name']}")
                rows[fixture["name"]] = failures
            report[mode] = rows
    finally:
        policy.set_mode("S0_baseline")
        shutil.rmtree(base, ignore_errors=True)
    return report


def main(argv: list[str]) -> int:
    report = run_all()
    names = [f["name"] for f in FIXTURES]
    width = max(len(n) for n in names) + 2
    print("mode".ljust(20) + "".join(n.ljust(width) for n in names) + "score")
    for mode, rows in report.items():
        cells = "".join(("ok" if not rows[n] else "FAIL").ljust(width) for n in names)
        ok = sum(1 for n in names if not rows[n])
        print(mode.ljust(20) + cells + f"{ok}/{len(names)}")
    print()
    for mode, rows in report.items():
        for name, failures in rows.items():
            if failures:
                print(f"{mode} / {name}: {'; '.join(failures)}")
    if "--json" in argv:
        out = Path(argv[argv.index("--json") + 1])
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

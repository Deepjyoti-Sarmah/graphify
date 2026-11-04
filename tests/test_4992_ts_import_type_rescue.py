"""`import('…')` written as a TypeScript TYPE must not become a runtime edge (#4992).

The dynamic-import rescue pass is a regex over raw source (#2575), so it cannot
see syntax context on its own. ``import('pkg').Page`` inside a type annotation
looks exactly like ``import('pkg').then(...)`` in executable code, and the
rescue emitted a ``dynamic_import`` edge plus a ``module`` stub node for the
package specifier. tree-sitter knows the difference; the tests below pin both
halves of it: every type-only position stays silent, and every runtime position
still emits exactly one edge.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from graphify.extract import extract, extract_js


def _write(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding=encoding, newline="")
    return path


def _dynamic(result: dict) -> list[dict]:
    return [e for e in result["edges"] if e["relation"] == "dynamic_import"]


def _nodes_for_package(result: dict, package: str) -> list[dict]:
    return [n for n in result["nodes"] if n.get("source_file") == package]


def _module_nodes(result: dict, package: str) -> list[dict]:
    return [n for n in _nodes_for_package(result, package) if n.get("type") == "module"]


# ── the reported case ─────────────────────────────────────────────────────────

def test_reported_import_type_annotation_emits_no_runtime_edge(tmp_path: Path):
    """The exact snippet from the issue: a qualified import type in a parameter."""
    path = _write(
        tmp_path / "example.ts",
        "export function accept(page: import('@playwright/test').Page): void {}\n",
    )

    result = extract_js(path)

    assert _dynamic(result) == []
    assert _nodes_for_package(result, "@playwright/test") == []
    # The declaration itself is still extracted; only the invented edge is gone.
    assert [n["label"] for n in result["nodes"] if n.get("label", "").startswith("accept")]


# ── type positions: all silent ───────────────────────────────────────────────

TYPE_POSITIONS = [
    ("parameter_annotation",
     "export function accept(page: import('pkg-a').Page): void {}\n", "pkg-a"),
    ("variable_annotation",
     "let x: import('pkg-b').Thing;\n", "pkg-b"),
    ("return_annotation",
     "function f(): import('pkg-c').T { throw new Error(); }\n", "pkg-c"),
    ("type_alias_bare",
     "type M = import('pkg-d');\n", "pkg-d"),
    ("type_alias_member",
     "type M = import('pkg-e').Thing;\n", "pkg-e"),
    ("type_query",
     "type Q = typeof import('pkg-f');\n", "pkg-f"),
    ("as_assertion",
     "const y = z as import('pkg-g').T;\n", "pkg-g"),
    ("generic_constraint",
     "function g<T extends import('pkg-h').B>() {}\n", "pkg-h"),
    ("array_annotation",
     "const v: import('pkg-i').T[] = [];\n", "pkg-i"),
    ("interface_property",
     "interface I { p: import('pkg-j').P }\n", "pkg-j"),
    ("class_field_annotation",
     "class C { p: import('pkg-k').P; }\n", "pkg-k"),
    ("call_type_argument",
     "declare function h<T>(): T;\nconst z = h<import('pkg-l').T>();\n", "pkg-l"),
]


@pytest.mark.parametrize("label,source,package", TYPE_POSITIONS, ids=[c[0] for c in TYPE_POSITIONS])
def test_type_position_import_is_not_a_runtime_dependency(
    tmp_path: Path, label: str, source: str, package: str
):
    path = _write(tmp_path / f"{label}.ts", source)

    result = extract_js(path)

    assert _dynamic(result) == [], f"{label}: type syntax produced a runtime edge"
    assert _nodes_for_package(result, package) == [], f"{label}: type syntax minted a module node"


# ── runtime positions: one edge each ─────────────────────────────────────────

RUNTIME_POSITIONS = [
    ("await_in_function",
     "export async function load() { return await import('pkg-m'); }\n", "pkg-m"),
    ("module_scope",
     "const m = import('pkg-n');\n", "pkg-n"),
    ("promise_then",
     "import('pkg-o').then(m => m.x);\n", "pkg-o"),
    ("ternary",
     "const x = c ? import('pkg-p') : import('pkg-p');\n", "pkg-p"),
    ("parenthesized",
     "const y = (import('pkg-r'));\n", "pkg-r"),
    ("void_expression",
     "void import('pkg-s');\n", "pkg-s"),
    ("as_expression_runtime_side",
     "const p = import('pkg-t') as Promise<{ x: number }>;\n", "pkg-t"),
    ("template_literal",
     "const t = import(`pkg-u`);\n", "pkg-u"),
    # A member access that is NOT called is still runtime code: reading
    # `.default` off the namespace object is the common form in CJS interop.
    ("member_default",
     "const mod = import('pkg-cc').default;\n", "pkg-cc"),
]


@pytest.mark.parametrize("label,source,package", RUNTIME_POSITIONS, ids=[c[0] for c in RUNTIME_POSITIONS])
def test_runtime_import_still_emits_one_edge(
    tmp_path: Path, label: str, source: str, package: str
):
    path = _write(tmp_path / f"{label}.ts", source)

    result = extract_js(path)

    edges = _dynamic(result)
    assert len(edges) == 1, f"{label}: expected exactly one dynamic_import, got {edges}"
    module_nodes = _module_nodes(result, package)
    assert len(module_nodes) == 1, f"{label}: runtime import must keep its module node"
    assert edges[0]["target"] == module_nodes[0]["id"]


def test_promise_chain_is_not_confused_with_a_qualified_type(tmp_path: Path):
    """The one pair a text-only gate cannot separate: `import('x').then` (runtime)
    and `import('x').Page` (type) differ only in what follows the dot."""
    runtime = _write(tmp_path / "runtime.ts", "import('pkg-v').then(m => m.x);\n")
    typed = _write(
        tmp_path / "typed.ts",
        "export function take(p: import('pkg-v').Page): void {}\n",
    )

    runtime_result = extract_js(runtime)
    typed_result = extract_js(typed)

    assert len(_dynamic(runtime_result)) == 1
    assert _dynamic(typed_result) == []


# ── combinations ─────────────────────────────────────────────────────────────

def test_type_and_runtime_span_one_specifier_emit_one_edge(tmp_path: Path):
    path = _write(
        tmp_path / "both.ts",
        "type T = import('pkg-w').T;\n"
        "export const load = () => import('pkg-w');\n",
    )

    result = extract_js(path)

    assert len(_dynamic(result)) == 1
    assert len(_module_nodes(result, "pkg-w")) == 1


def test_static_import_survives_beside_a_type_only_import(tmp_path: Path):
    """A static import mints a ref edge and no module node; the type-only rescue
    used to add a second, false edge plus a module node for the same package."""
    path = _write(
        tmp_path / "static.ts",
        "import { Page } from '@playwright/test';\n"
        "export function accept(page: import('@playwright/test').Page): void {}\n",
    )

    result = extract_js(path)

    assert _dynamic(result) == []
    static = [e for e in result["edges"] if e["relation"] == "imports_from"]
    assert len(static) == 1
    assert _nodes_for_package(result, "@playwright/test") == []


def test_tsconfig_alias_import_type_emits_no_edge(tmp_path: Path):
    _write(tmp_path / "tsconfig.json", json.dumps({"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}))
    _write(tmp_path / "src/lib/types.ts", "export type T = { a: number }\n")
    path = _write(
        tmp_path / "src/use.ts",
        "export function take(x: import('@/lib/types').T): void {}\n",
    )

    result = extract_js(path)

    assert _dynamic(result) == []


def test_crlf_and_non_ascii_keep_the_type_offset_aligned(tmp_path: Path):
    """Offsets reach the rescue pass as bytes and are mapped to text positions, so
    a CRLF line ending and a multi-byte character before the type must not shift
    the skip."""
    path = _write(
        tmp_path / "crlf.ts",
        "// note: \u00e9\u00e9\u00e9\r\n"
        "type T = import('pkg-x').T;\r\n"
        "export async function load() { return await import('pkg-y'); }\r\n",
    )

    result = extract_js(path)

    labels = [e["target"] for e in _dynamic(result)]
    assert labels == ["pkg_y"], "the runtime import must be the only one rescued"


def test_jsx_type_annotation_and_runtime_import_in_tsx(tmp_path: Path):
    typed = _write(
        tmp_path / "typed.tsx",
        "export const C = (p: import('pkg-z').P) => null;\n",
    )
    runtime = _write(
        tmp_path / "runtime.tsx",
        "export const L = () => import('pkg-aa');\n",
    )

    assert _dynamic(extract_js(typed)) == []
    assert len(_dynamic(extract_js(runtime))) == 1


def test_plain_js_dynamic_import_unaffected(tmp_path: Path):
    path = _write(tmp_path / "plain.js", "export const load = () => import('pkg-bb');\n")

    result = extract_js(path)

    assert len(_dynamic(result)) == 1


# ── end to end ───────────────────────────────────────────────────────────────

def test_type_only_import_never_reaches_the_built_graph(tmp_path: Path):
    _write(tmp_path / "src/lib.ts", "export const lib = 1\n")
    _write(
        tmp_path / "src/app.ts",
        "export function accept(page: import('@playwright/test').Page): void {}\n"
        "export const load = () => import('./lib')\n",
    )

    result = extract([tmp_path / "src/lib.ts", tmp_path / "src/app.ts"], root=tmp_path)

    relations = sorted(e["relation"] for e in result["edges"])
    assert "dynamic_import" in relations
    dynamic_targets = {e.get("target_file") or e["target"] for e in _dynamic(result)}
    assert not any("playwright" in str(t) for t in dynamic_targets), dynamic_targets
    assert all(n.get("source_file") != "@playwright/test" for n in result["nodes"])

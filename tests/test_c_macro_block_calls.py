"""Calls in function-like macro blocks belong to the enclosing function (#5999)."""

import pytest

from graphify.extract import extract


def _calls(tmp_path, filename, source):
    path = tmp_path / filename
    path.write_text(source, encoding="utf-8")
    graph = extract([path], root=tmp_path, cache_root=tmp_path / "cache")
    labels = {node["id"]: node["label"] for node in graph["nodes"]}
    return {
        (labels[edge["source"]], labels[edge["target"]])
        for edge in graph["edges"] if edge["relation"] == "calls"
    }


@pytest.mark.parametrize("suffix", ["c", "cpp"])
def test_calls_inside_and_after_macro_block(tmp_path, suffix):
    assert _calls(tmp_path, f"example.{suffix}", """\
void work(void) {}
void after(void) {}
void process_all(void) {
    foreach_item(it) {
        work();
    }
    after();
}
""") == {("process_all()", "work()"), ("process_all()", "after()")}


def test_cpp_typed_macro_argument_keeps_body_calls(tmp_path):
    assert _calls(tmp_path, "example.cpp", """\
void work(void) {}
void process_all(void) {
    BOOST_FOREACH(int item, items) { work(); }
}
""") == {("process_all()", "work()")}


def test_gnu_c_nested_function_body_is_not_an_enclosing_call(tmp_path):
    calls = _calls(tmp_path, "example.c", """\
void work(void) {}
void process_all(void) {
    void nested(void) { work(); }
}
""")
    assert ("process_all()", "work()") not in calls


def test_cpp_method_owns_its_own_body_calls(tmp_path):
    calls = _calls(tmp_path, "example.cpp", """\
void work(void) {}
struct Worker {
    void run() { work(); }
};
void process_all(void) {
    Worker worker;
    worker.run();
}
""")
    assert (".run()", "work()") in calls
    assert ("process_all()", "work()") not in calls


def test_cpp_local_constructor_is_not_an_enclosing_call(tmp_path):
    calls = _calls(tmp_path, "example.cpp", """\
void work(void) {}
void process_all(void) {
    struct Local {
        Local() { work(); }
    };
}
""")
    assert ("process_all()", "work()") not in calls

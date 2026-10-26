"""Lock contention for an incremental ``graphify update`` request (#4740).

A rebuild request can lose the per-repo lock. The question these tests pin is
what happens to the request afterwards, and the answers differ per fix:

    I1  no silent drop        the losing request leaves evidence the drain can
                              act on, or tells its caller it was not served
    I2  not self-upgraded     a caller that wins the lock still runs the pass it
                              asked for, never a full one driven by its own note
    I3  honoured by the drain a recorded request makes the changed file rebuild
                              when the winner consumes the record
    I4  no regression         .pending_full / .pending_changes keep their meaning,
                              and a queued full marker still upgrades a blocking
                              incremental caller

Determinism: the real ``_rebuild_lock`` and the real queue files are used, no
sleeps. Contention is created by holding the lock in this process, which works
because ``flock`` is per open file description, so a second open conflicts even
here. Content changes are paired with an explicit mtime bump so the manifest
comparison hashes the file rather than depending on filesystem timestamp
granularity.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

import graphify.extract as extract_mod
from graphify.watch import (
    _drain_pending,
    _drain_pending_full,
    _queue_pending,
    _queue_pending_full,
    _rebuild_code,
    _rebuild_lock,
)

OUT = "graphify-out"


def _corpus(root: Path) -> Path:
    (root / "src").mkdir(parents=True, exist_ok=True)
    for name in ("a", "b", "c"):
        (root / "src" / f"{name}.py").write_text(f"def f{name}():\n    return 1\n")
    (root / "src" / "uses.py").write_text(
        "from src.a import fa\n\ndef use():\n    return fa()\n"
    )
    return root


@pytest.fixture()
def built(tmp_path: Path) -> Path:
    root = _corpus(tmp_path / "corpus")
    assert _rebuild_code(root, acquire_lock=False) is True
    assert (root / OUT / "manifest.json").exists()
    return root


def _spy_extract(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []
    real = extract_mod.extract

    def spy(targets, **kwargs):
        calls.append(sorted(Path(p).name for p in targets))
        return real(targets, **kwargs)

    monkeypatch.setattr(extract_mod, "extract", spy)
    return calls


def _edit(root: Path, name: str, body: str) -> Path:
    """Change one file and move its mtime past the manifest row, without sleeping."""
    path = root / "src" / name
    path.write_text(body)
    stamp = time.time() + 120
    os.utime(path, (stamp, stamp))
    return path


def _artifacts(root: Path) -> list[str]:
    """Pending records a drain would consume."""
    return sorted(p.name for p in (root / OUT).iterdir() if p.name.startswith(".pending"))


def _contend(root: Path, **kwargs):
    """Hold the real lock, make one request, release, and report both outcomes.

    Returns ``(outcome, artifacts)`` where ``outcome`` is the return value or the
    exception the caller got.
    """
    out = root / OUT
    with _rebuild_lock(out, blocking=False) as got:
        assert got, "the test failed to take the lock, so this is not a contention test"
        try:
            outcome = _rebuild_code(root, **kwargs)
        except BaseException as exc:  # noqa: BLE001 - the point is what the caller sees
            outcome = exc
    return outcome, _artifacts(root)


def _refused(outcome) -> bool:
    """The caller was told it was not served, rather than being given a plain False."""
    return isinstance(outcome, BaseException) or outcome is None


# --- I1 -------------------------------------------------------------------


def test_i1_contended_incremental_request_is_not_silently_dropped(built: Path) -> None:
    outcome, artifacts = _contend(
        built, incremental=True, acquire_lock=True, block_on_lock=False
    )

    assert artifacts or _refused(outcome), (
        "a contended incremental request was dropped: it left no pending record "
        f"and its caller got an indistinguishable result (outcome={outcome!r}, "
        f"pending={artifacts})"
    )


# --- I2 -------------------------------------------------------------------


def test_i2_incremental_caller_that_wins_the_lock_does_not_upgrade_itself(
    built: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _edit(built, "a.py", "def fa():\n    return 11\n")
    calls = _spy_extract(monkeypatch)

    assert _rebuild_code(built, incremental=True, acquire_lock=True, block_on_lock=True) is True

    assert calls == [["a.py"]], f"an incremental caller re-extracted {calls}"


# --- I3 -------------------------------------------------------------------


def test_i3_a_recorded_request_rebuilds_the_changed_file_through_the_drain(
    built: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _edit(built, "a.py", "def fa():\n    return 12\n")
    outcome, artifacts = _contend(
        built, incremental=True, acquire_lock=True, block_on_lock=False
    )
    if not artifacts:
        if _refused(outcome):
            pytest.skip("this branch refuses the request instead of recording it")
        pytest.fail(
            "nothing was recorded, so the drain has nothing to honour "
            f"(outcome={outcome!r})"
        )

    out = built / OUT
    # Consume the record the way the winner does, with the real helpers, then run
    # the pass the record asks for. Nothing here re-asks as a fresh caller: the
    # record must exist before the drain, and the drain must be what drives the
    # rebuild.
    queued_full = _drain_pending_full(out)
    queued_paths = _drain_pending(out)
    # _drain_incremental_marker takes a corpus root, unlike the watch helpers
    # above, because the marker is owned by whichever branch adds it.
    queued_incremental = (
        _drain_incremental_marker(built) if _has_incremental_marker(built) else False
    )
    assert _artifacts(built) == [], "the drain left a record behind"

    calls = _spy_extract(monkeypatch)
    if queued_full:
        ok = _rebuild_code(built, acquire_lock=False)
    elif queued_paths:
        ok = _rebuild_code(built, changed_paths=queued_paths, acquire_lock=False)
    elif queued_incremental:
        ok = _rebuild_code(built, incremental=True, acquire_lock=False)
    else:  # pragma: no cover - guarded by the artifacts check above
        pytest.fail("a record exists that no helper drains")

    assert ok is True
    assert any("a.py" in call for call in calls), (
        f"the recorded request did not rebuild the changed file (extracted {calls})"
    )


def _has_incremental_marker(root: Path) -> bool:
    return any(name == ".pending_incremental" for name in _artifacts(root))


def _drain_incremental_marker(root: Path) -> bool:
    """Drain a branch's own incremental marker, if that branch added one.

    Kept here rather than imported so this file works on every option branch and
    on the unmodified base, where the helper does not exist.
    """
    marker = root / OUT / ".pending_incremental"
    try:
        marker.unlink()
    except FileNotFoundError:
        return False
    return True


# --- I4 -------------------------------------------------------------------


def test_i4_pending_full_and_pending_changes_keep_their_semantics(built: Path) -> None:
    out = built / OUT

    _queue_pending_full(out)
    assert (out / ".pending_full").exists()
    assert _drain_pending_full(out) is True
    assert not (out / ".pending_full").exists()
    assert _drain_pending_full(out) is False

    _queue_pending(out, [Path("/x/a.py"), Path("/x/a.py"), Path("/y/b.py")])
    assert [str(p) for p in _drain_pending(out)] == ["/x/a.py", "/y/b.py"]
    assert _drain_pending(out) == []


def test_i4_a_queued_full_marker_still_upgrades_a_blocking_incremental_caller(
    built: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _queue_pending_full(built / OUT)
    calls = _spy_extract(monkeypatch)

    assert _rebuild_code(built, incremental=True, acquire_lock=True, block_on_lock=True) is True

    assert calls == [["a.py", "b.py", "c.py", "uses.py"]], (
        f"a queued full marker no longer produces a full pass (extracted {calls})"
    )

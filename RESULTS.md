# What a lock-losing incremental request leaves behind (#4740)

Measurement only. Five candidate fixes, one branch each, no recommendation.

## The finding

`_rebuild_code(watch_path, incremental=True, acquire_lock=True, block_on_lock=False)`
derives its change set from the manifest *inside* the lock, so it names no paths
and queues nothing before the attempt. Losing the lock therefore printed
"nothing to queue" and returned `False`, which is the same result a caller gets
when its change set *was* recorded and will run. The request was dropped with no
record and no way to tell the two outcomes apart.

## Harness

`tests/test_update_lock_contention.py` on `test/4740-lock-triage`. Real
`_rebuild_lock`, real queue files, no monkeypatching of the lock, the queue, or
`_rebuild_code`. Contention is created by holding the lock in-process, which
works because `flock` is per open file description:

```text
first acquisition : True
nested acquisition: False      <- two opens in the same process really do conflict
```

Four invariants, one test each (I4 has two):

| id | invariant |
|---|---|
| I1 | a contended incremental request leaves a record, or tells its caller it was not served |
| I2 | a caller that wins the lock runs the pass it asked for, never one forced by its own marker |
| I3 | a recorded request makes the changed file rebuild when the winner drains it |
| I4 | `.pending_full` / `.pending_changes` semantics are unchanged, and a queued full marker still upgrades a blocking incremental caller |

Determinism: content changes are paired with an explicit `os.utime` bump, so no
test sleeps and no test depends on filesystem timestamp granularity.

### Red gate, unmodified source

```text
E  AssertionError: a contended incremental request was dropped: it left no pending
   record and its caller got an indistinguishable result (outcome=False, pending=[])
E  assert ([] or False)
E   +  where False = _refused(False)
FAILED ...::test_i1_contended_incremental_request_is_not_silently_dropped
FAILED ...::test_i3_a_recorded_request_rebuilds_the_changed_file_through_the_drain
2 failed, 3 passed
```

I3 is red on the base for the same reason: nothing was recorded, so there is
nothing for the drain to honour. I2 and I4 are green on the base by design, so
they are the guard that no option regresses existing behaviour.

## Results

`n/a (skip)` where an option refuses the request instead of recording it: there
is no record to drain, so I3 skips rather than passing vacuously.

| | I1 | I2 | I3 | I4 | full suite | files | lines | under contention |
|---|---|---|---|---|---|---|---|---|
| base | **red** | green | **red** | green | 2 failed, 8746 passed, 15 skipped, 1 xfailed | tests only | +227 harness | dropped, return `False` |
| opt1 | green | green | green | green | 8748 passed, 15 skipped, 1 xfailed | 1 src | +46 / -8 | derived incremental pass |
| opt2 | green | green | green | green | 8748 passed, 15 skipped, 1 xfailed | 1 src | +20 / -14 | full pass |
| opt3 | green | green | n/a (skip) | green | 8747 passed, 16 skipped, 1 xfailed | 1 src | +15 | refused, raises |
| opt4 | green | green | n/a (skip) | green | 8747 passed, 16 skipped, 1 xfailed | 1 src (+1 test) | +9 | refused, raises |
| opt5 | green | green | n/a (skip) | green | 8747 passed, 16 skipped, 1 xfailed | 1 src | +14 | dropped, but loud |

| | new state file | risks | assertion changed |
|---|---|---|---|
| opt1 | `.pending_incremental` | a marker older versions do not know (they ignore it, so nothing breaks, but a stale one left by a crash asks for one extra derived pass) | no |
| opt2 | none (reuses `.pending_full`) | loses the write-before-attempt crash safety, so a crash between the failed attempt and the record drops the request; changes *when* every non-blocking kind records; a blocking caller no longer pre-records | no (its first draft broke an existing test; the implementation was fixed, not the test) |
| opt3 | none | new exception type, so a caller that only checks the bool now gets a traceback; the work is not done unless the caller retries | no |
| opt4 | none | forbids the call shape instead of handling it; callers must know to block | **yes**, see below |
| opt5 | none | the request is still not done, only visible; needs a re-run | no |

### Mutations

Each option's core line removed, showing the relevant test going red again.

```text
opt1  marker write removed        -> I1 red:
      AssertionError: a contended incremental request was dropped: it left no pending
      record and its caller got an indistinguishable result (outcome=False, pending=[])

opt2  full marker written BEFORE the lock attempt (the self-upgrade trap) -> I2 red:
      AssertionError: an incremental caller re-extracted [['a.py', 'b.py', 'c.py', 'uses.py']]
      assert [['a.py', 'b.py', 'c.py', 'uses.py']] == [['a.py']]

opt3  raise removed              -> I1 red (same drop message as opt1)

opt4  blocking requirement removed -> I1 red (same drop message as opt1)

opt5  loud guard removed         -> I1 red (same drop message as opt1)
```

opt2's mutation is the most informative: writing the record before the attempt
makes an incremental caller upgrade *itself* to a full rebuild, re-extracting all
four files instead of the one that changed.

### opt4's test adjustment

opt4 refuses `incremental=True` with `block_on_lock=False` outright, which is a
shape an existing test used:

```text
E  ValueError: an incremental rebuild must block on the lock: pass block_on_lock=True
   (request for .../test_incremental_does_not_queu0/corpus was refused)
FAILED tests/test_update_incremental.py::test_incremental_does_not_queue_a_full_rebuild
```

That test now blocks (`block_on_lock=True`), in its own commit. The property it
asserts is unchanged: an incremental caller must not leave a `.pending_full`
marker for someone else. Nothing was weakened to make an option pass.

## Suite runs

Every run with `PYTHONPATH` pointed at its own tree, so the tests that shell out
to `sys.executable -m graphify` load the tree under test rather than the
installed package.

```text
triage (harness, fixed)   2 failed, 8746 passed, 15 skipped, 1 xfailed   532.78s
opt1                      8748 passed, 15 skipped, 1 xfailed             524.52s
opt2                      8748 passed, 15 skipped, 1 xfailed             462.01s
opt3                      8747 passed, 16 skipped, 1 xfailed             538.88s
opt4                      8747 passed, 16 skipped, 1 xfailed             536.42s
opt5                      8747 passed, 16 skipped, 1 xfailed             540.87s
```

opt1's first run failed one unrelated test,
`tests/test_language_override_lifecycle.py::test_watch_root_config_lifecycle_rebuilds_and_refreshes_event_mapping[delete]`,
a timing-sensitive watcher test that drives a monkeypatched `time.sleep`. It
passes in isolation, as a whole file, and in the re-run above, which ran with one
fewer concurrent suite. Recorded rather than hidden.

## Three things the measurement turned up

**The harness had a bug, and fixing it moved nothing.** I3's first version passed
the output directory to a helper that expects a corpus root, so it died with
`FileNotFoundError: .../graphify-out/graphify-out` instead of reporting the
missing record. Fixed in `f07b74bc` and cherry-picked into every option branch.
The red gate still fails I1 and I3 for the intended reasons, with identical
counts.

**opt2's first draft broke an existing invariant, and the fix belongs in the
implementation.** `tests/test_watch.py::test_rebuild_code_empty_change_set_does_not_claim_queued`
(#4274) pins that an empty change set neither prints "changes queued" nor writes a
queue file. The draft treated a falsy `changed_paths` as "no path list" and wrote
`.pending_full`, so a caller with *no work* asked the winner for a full
re-extract, and the message claimed a queue that did not happen:

```text
E  AssertionError: assert 'changes queued' not in '... - changes queued.\n'
FAILED tests/test_watch.py::test_rebuild_code_empty_change_set_does_not_claim_queued
```

I corrected the branch instead of the test, because that invariant is real rather
than cosmetic. `changed_paths=[]` now records nothing and reports
"nothing to queue"; only the two `None` cases (incremental, and full with no
list) write `.pending_full`.

**opt1 and opt2 put a `.pending_full`-shaped record and a new one side by side.**
opt1's marker says "run a derived pass"; opt2's says "run everything". They land
in the same place (the winner's drain) with very different costs, which is the
main axis the two differ on.

## What each option guarantees

Under contention, an incremental `graphify update` either

- (a) becomes a derived incremental pass the winner runs, doing exactly the work asked (opt1),
- (b) becomes a full pass the winner runs, doing more work than asked (opt2),
- (c) is refused with something the caller can detect, doing no work (opt3, opt4, opt5).

## Branches

```text
test/4740-lock-triage    harness + its fix
test/4740-lock-opt1      .pending_incremental marker
test/4740-lock-opt2      lock first, record after
test/4740-lock-opt3      fail loud
test/4740-lock-opt4      require blocking
test/4740-lock-opt5      accept, document, warn loudly
```

One source commit per option branch, except opt4 which also carries the one test
adjustment. Nothing pushed, no PR touched, no option chosen.

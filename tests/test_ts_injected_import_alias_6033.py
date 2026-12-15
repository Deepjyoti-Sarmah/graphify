"""Regression candidates for named aliased imports on typed TS fields (#6033)."""
import pytest

from graphify.extract import extract

ROOM = "export class GameRoom { endGame() {} }"
ALIAS = 'import { GameRoom as Host } from "./room";'
FIELD = 'constructor(private host: Host) {}'
RUN = 'run() { this.host.endGame(); }'


@pytest.mark.parametrize(("files", "expected"), [
    pytest.param({"use.ts": f"{ALIAS} class Manager {{ {FIELD} {RUN} }}"}, {"room.ts"}, id="constructor"),
    pytest.param({"use.ts": f"{ALIAS} class Manager {{ private host!: Host; {RUN} }}"}, {"room.ts"}, id="declaration"),
    pytest.param({"use.ts": f'{ALIAS.replace("import", "import type")} class Manager {{ {FIELD} {RUN} }}'}, {"room.ts"}, id="type-only"),
    pytest.param({"base.ts": f"{ALIAS} export class Base {{ {FIELD.replace('private', 'protected')} }}",
                  "use.ts": f'import {{ Base }} from "./base"; class Manager extends Base {{ {RUN} }}'},
                 {"room.ts"}, id="inherited"),
    pytest.param({"barrel.ts": 'export { GameRoom as Room } from "./room";',
                  "use.ts": f'import {{ Room as Host }} from "./barrel"; class Manager {{ {FIELD} {RUN} }}'},
                 {"room.ts"}, id="renamed-barrel"),
    pytest.param({"decoy.ts": ROOM,
                  "use.ts": f'import "./decoy"; {ALIAS} class Manager {{ {FIELD} {RUN} }}'},
                 {"room.ts"}, id="visible-same-name"),
    pytest.param({"host.ts": 'export class Host { endGame() {} }',
                  "use.ts": f'import "./host"; {ALIAS.replace("./room", "external-package")} class Manager {{ {FIELD} {RUN} }}'},
                 set(), id="external-with-local-decoy"),
    pytest.param({"use.ts": f"{ALIAS} class Manager<Host extends {{ endGame(): void }}> {{ {FIELD} {RUN} }}"},
                 set(), id="shadowed-import"),
    pytest.param({"decoy.ts": ROOM,
                  "barrel.ts": 'export * from "./room"; export * from "./decoy";',
                  "use.ts": f'{ALIAS.replace("./room", "./barrel")} class Manager {{ {FIELD} {RUN} }}'},
                 set(), id="ambiguous-star-barrel"),
])
def test_aliased_field_receiver(tmp_path, files, expected):
    for name, text in {"room.ts": ROOM, **files}.items():
        (tmp_path / name).write_text(text + "\n")
    graph = extract(sorted(tmp_path.glob("*.ts")), root=tmp_path,
                    cache_root=tmp_path / "graphify-out", parallel=False)
    by_id = {node["id"]: node for node in graph["nodes"]}
    callers = {nid for nid, node in by_id.items()
               if node["label"] == ".run()" and node["source_file"] == "use.ts"}
    assert len(callers) == 1
    assert any(node["label"] == ".endGame()" and node["source_file"] == "room.ts"
               for node in by_id.values())
    targets = {by_id[edge["target"]]["source_file"] for edge in graph["edges"]
               if edge["relation"] == "calls" and edge["source"] in callers
               and by_id[edge["target"]]["label"] == ".endGame()"}
    assert targets == expected

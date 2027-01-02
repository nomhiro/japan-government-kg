"""本番のKGのイメージを替える道具の検査。Azureには出ない。"""
import copy
import importlib.util
import json
import types
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "set_fuseki_image", Path(__file__).resolve().parents[1] / "scripts" / "set-fuseki-image.py"
)
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)

OLD, NEW = "example.test/kg:old", "example.test/kg:new"
SECRET = "secret-value"


def _app() -> dict:
    return {
        "id": "/x",
        "location": "Japan East",
        "identity": {"type": "UserAssigned"},
        "properties": {
            "provisioningState": "Succeeded",
            "latestRevisionName": "r1",
            "latestReadyRevisionName": "r1",
            "configuration": {"ingress": {"fqdn": SECRET}},
            "template": {
                "revisionSuffix": "",
                "containers": [
                    {"name": "fuseki", "image": OLD, "env": [{"name": "JVM_ARGS", "value": "-Xmx768m"}],
                     "resources": {"cpu": 0.75, "memory": "1.5Gi", "ephemeralStorage": "4Gi"}},
                    {"name": "api", "image": "example.test/api:1", "env": [{"name": "A", "value": SECRET}],
                     "probes": [{"type": "Readiness"}]},
                ],
                "scale": {"minReplicas": 1, "maxReplicas": 1, "rules": None},
                "volumes": None,
            },
        },
    }


class _Azure:
    """`az rest` の代役。書いた後、`states` の順に状態が変わる。"""

    def __init__(self, states):
        self.app, self.states, self.sent, self.calls = _app(), list(states), None, []
        self.broken = ""

    def __call__(self, args, **kwargs):
        self.calls.append(args)
        method = args[args.index("--method") + 1]
        if method == self.broken:
            return types.SimpleNamespace(returncode=1, stdout=SECRET.encode(), stderr=SECRET.encode())
        if method == "patch":
            path = args[args.index("--body") + 1].removeprefix("@")
            self.sent = json.loads(Path(path).read_text(encoding="utf-8"))
            self.app["properties"]["template"] = copy.deepcopy(self.sent["properties"]["template"])
            return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        if self.sent and self.states:
            self.app["properties"] |= self.states.pop(0)
        return types.SimpleNamespace(returncode=0, stdout=json.dumps(self.app).encode(), stderr=b"")


DONE = {"provisioningState": "Succeeded", "latestRevisionName": "r2", "latestReadyRevisionName": "r2"}


@pytest.fixture
def azure(monkeypatch):
    monkeypatch.setenv("APP_ID", "/subscriptions/x/containerApps/y")
    monkeypatch.setattr(mod.time, "sleep", lambda seconds: None)

    def start(*states):
        fake = _Azure(states)
        monkeypatch.setattr(mod.subprocess, "run", fake)
        return fake

    return start


def test_only_the_image_of_fuseki_changes(azure):
    """配列は丸ごと置き換わる。落とした欄は、本番から消える(最小の台数、環境変数、api の設定)。"""
    fake = azure(DONE)
    assert mod.main(["set", NEW]) == 0
    expected = _app()["properties"]["template"]
    expected["containers"][0]["image"] = NEW
    assert fake.sent == {"location": "Japan East", "properties": {"template": expected}}


def test_a_used_revision_suffix_is_not_sent_again():
    app = _app()
    app["properties"]["template"]["revisionSuffix"] = "v1"
    assert mod.patch_body(app, NEW)["properties"]["template"]["revisionSuffix"] == ""
    assert app["properties"]["template"]["revisionSuffix"] == "v1"


def test_it_waits_for_the_new_revision_to_be_ready(azure):
    fake = azure(
        {},  # 書いた直後は、まだ前の状態が返りうる
        {"provisioningState": "InProgress"},
        {"provisioningState": "Succeeded", "latestRevisionName": "r2"},  # まだ動いていない
        DONE,
    )
    assert mod.main(["set", NEW]) == 0
    assert not fake.states


@pytest.mark.parametrize("states", [[{"provisioningState": "Failed"}], [{"latestRevisionName": "r2"}]])
def test_a_deployment_that_does_not_finish_is_a_failure(azure, states):
    azure(*states)
    assert mod.main(["set", NEW]) == 1


def test_setting_the_same_image_does_not_wait_for_a_new_revision(azure):
    azure()
    assert mod.main(["set", OLD]) == 0


def test_show_prints_only_the_image(azure, capsys):
    azure()
    assert mod.main(["show", "api"]) == 0
    assert capsys.readouterr().out == "example.test/api:1\n"
    assert mod.main(["show", "none"]) == 1


@pytest.mark.parametrize("broken", ["get", "patch"])
def test_a_failure_does_not_show_the_answer(azure, capsys, broken):
    azure().broken = broken
    assert mod.main(["set", NEW]) == 1
    assert SECRET not in str(capsys.readouterr())

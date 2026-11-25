import json
import sys
import textwrap

import pytest

from moshit.effectcraft.client import EffectCraftError, Session

FAKE = textwrap.dedent('''\
    import json, os, sys
    args = sys.argv[1:]
    steps = json.load(open(args[args.index("--commands") + 1]))
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps({"argv": args, "steps": steps}) + "\\n")
    mode = os.environ.get("FAKE_MODE", "ok")
    if mode == "ok":
        res = [{"command": s["command"], "result": {"n": i}} for i, s in enumerate(steps)]
        print(json.dumps({"result": res, "saved": "x"} if "--save" in args else res))
    elif mode == "error":
        print(json.dumps({"error": "layer.rename: no such layer (step 2)"}))
        print("effectcraft-cli run: layer.rename: no such layer (step 2)", file=sys.stderr)
        sys.exit(1)
    elif mode == "garbage":
        print("not json")
    elif mode == "hang":
        import time; time.sleep(30)
''')


@pytest.fixture
def fake(tmp_path, monkeypatch):
    script = tmp_path / "fake_ec.py"
    script.write_text(FAKE)
    wrapper = tmp_path / "fake-effectcraft-cli"
    wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {script} \"$@\"\n")
    wrapper.chmod(0o755)
    log = tmp_path / "log.jsonl"
    monkeypatch.setenv("FAKE_LOG", str(log))
    return str(wrapper), log


def _calls(log):
    return [json.loads(l) for l in log.read_text().splitlines()]


def test_needs_exactly_one_target(tmp_path):
    with pytest.raises(ValueError):
        Session()
    with pytest.raises(ValueError):
        Session(project=tmp_path / "p.ecproj", bridge_port=9877)


def test_argv_project_and_bridge(tmp_path):
    p = tmp_path / "p.ecproj"
    s = Session(project=p, cli="ec")
    assert s.project == p and s.bridge_port is None
    assert s.argv(tmp_path / "c.json", save=True) == \
        ["ec", "run", "--commands", str(tmp_path / "c.json"), "--json",
         "--project", str(p), "--save"]
    assert "--save" not in s.argv(tmp_path / "c.json", save=False)
    b = Session(bridge_port=9877, cli="ec")
    assert b.argv(tmp_path / "c.json", save=True) == \
        ["ec", "run", "--commands", str(tmp_path / "c.json"), "--json",
         "--bridge", "9877"]


def test_run_returns_results_in_order(fake, tmp_path):
    cli, log = fake
    s = Session(project=tmp_path / "p.ecproj", cli=cli)
    out = s.run([("comp.info", {}), ("markers.list", {"layer": 2})], save=True)
    assert out == [{"n": 0}, {"n": 1}]
    (call,) = _calls(log)
    assert call["steps"] == [{"command": "comp.info", "params": {}},
                             {"command": "markers.list", "params": {"layer": 2}}]
    assert "--save" in call["argv"]
    assert s.call("comp.info") == {"n": 0}            # bare-list reply form
    assert s.run([]) == [] and len(_calls(log)) == 2


def test_errors_carry_step(fake, tmp_path, monkeypatch):
    cli, _ = fake
    s = Session(bridge_port=9877, cli=cli)
    monkeypatch.setenv("FAKE_MODE", "error")
    with pytest.raises(EffectCraftError) as e:
        s.run([("comp.info", {}), ("layer.rename", {"name": "x"})])
    assert e.value.step == 2 and e.value.command == "layer.rename"
    assert "no such layer" in str(e.value)
    monkeypatch.setenv("FAKE_MODE", "garbage")
    with pytest.raises(EffectCraftError):
        s.call("comp.info")


def test_timeout(fake, tmp_path, monkeypatch):
    cli, _ = fake
    monkeypatch.setenv("FAKE_MODE", "hang")
    with pytest.raises(EffectCraftError):
        Session(bridge_port=1, cli=cli, timeout=1.0).call("comp.info")

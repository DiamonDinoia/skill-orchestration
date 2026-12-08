"""Tests of scripts/models.py against a stub gateway (http.server in a thread). No network.

Runs standalone (python3 tests/test_models.py) and under pytest. Each test prints what it proved.
"""
import contextlib
import fcntl
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts/models.py"
sys.path.insert(0, str(ROOT / "scripts"))
import models  # noqa: E402

ANSWERS = ["1591", "30", "BLUE", "2,3,5,7,11", "5", "31", '{"n": 9}', "Saturday"]
BY_PROMPT = {p: i for i, (p, _) in enumerate(models.EVAL)}
POLICY = json.loads(models.routing_file().read_text())


def test_stub_answers_match_eval():  # control: the stub's correct answers pass the real patterns
    import re
    assert len(ANSWERS) == len(models.EVAL)
    for a, (_, pat) in zip(ANSWERS, models.EVAL):
        assert re.fullmatch(pat, a), (a, pat)
    print("eval control: the 8 stub answers fullmatch the 8 eval patterns")


# mode: normal, 500, hang, nullcontent, think; right = indexes of the tasks answered correctly
def beh(right=range(8), sleep=0.0, mode="normal", null_task=None):
    return {"right": set(right), "sleep": sleep, "mode": mode, "null_task": null_task}


class Stub:
    def __init__(self, behaviours, key="sekret"):
        self.behaviours, self.key = behaviours, key
        self.auth, self.calls = [], []
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, obj, code=200):
                data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except BrokenPipeError:  # the client gave up after its timeout
                    pass

            def do_GET(self):
                stub.auth.append(self.headers.get("Authorization"))
                assert self.path == "/v1/models"
                self.reply({"data": [{"id": i} for i in stub.behaviours]})

            def do_POST(self):
                stub.auth.append(self.headers.get("Authorization"))
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                b = stub.behaviours[body["model"]]
                task = BY_PROMPT[body["messages"][0]["content"]]
                stub.calls.append((body["model"], task, body["max_tokens"], body["temperature"]))
                time.sleep(b["sleep"])
                if b["mode"] == "500":
                    return self.reply({"error": "boom"}, 500)
                if b["mode"] == "hang":
                    return self.reply({"choices": []})  # arrives after the client timeout
                answer = ANSWERS[task] if task in b["right"] else "no idea"
                msg = {"content": answer}
                if b["mode"] == "nullcontent" and task == b["null_task"]:
                    msg = {"content": None, "reasoning_content": ANSWERS[task]}
                if b["mode"] == "think":
                    msg = {"content": f"<think>\nhmm {ANSWERS[(task + 1) % 8]}\n</think>\n\n{answer}\n"}
                self.reply({"choices": [{"message": msg}]})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *a):
        self.server.shutdown()
        self.server.server_close()


@contextlib.contextmanager
def env(stub=None, timeout_s=5, extra_providers=None, routing=None):
    """A temp HOME with the opencode config pointing at the stub, a temp cache dir and a policy override."""
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "key.txt").write_text("sekret\n")
        providers = dict(extra_providers or {})
        if stub:
            providers["flatiron"] = {"package": models.PACKAGE,
                                     "settings": {"baseURL": stub.url, "apiKey": "{file:~/key.txt}"}}
        (d / "xdg/opencode").mkdir(parents=True)
        (d / "xdg/opencode/opencode.json").write_text(json.dumps({"providers": providers}))
        policy = json.loads(json.dumps(routing or POLICY))
        policy["scoring"]["timeout_s"] = timeout_s
        (d / "policy.json").write_text(json.dumps(policy))
        e = {**os.environ, "HOME": str(d), "XDG_CONFIG_HOME": str(d / "xdg"), "ORCHESTRATION_CACHE_DIR": str(d / "cache"),
             "ORCHESTRATION_ROUTING_FILE": str(d / "policy.json"), "PATH": str(d / "bin") + os.pathsep + os.environ["PATH"]}
        yield d, e


def run(e, *args, timeout=120):
    r = subprocess.run([sys.executable, str(SCRIPT), *args], env=e, capture_output=True, text=True, timeout=timeout)
    return r


def refreshed(stub, **kw):
    with env(stub, **kw) as (d, e):
        r = run(e, "--refresh")
        assert r.returncode == 0, r.stderr
        return json.loads((d / "cache/models.json").read_text()), json.loads((d / "cache/opencode.json").read_text()), r


MIX = {"fast_good": beh(), "slow_good": beh(sleep=0.1), "mid": beh(right=range(6), sleep=0.03),
       "half": beh(right=range(4)), "wrong": beh(right=[]), "err500": beh(mode="500"), "hang": beh(mode="hang", sleep=1.5)}


def test_scoring_ranks_good_fast_above_wrong_and_slow():
    with Stub(MIX) as s:
        c, _, _ = refreshed(s, timeout_s=0.5)
        scores = {k.split("/")[1]: v["score"] for k, v in c["models"].items()}
        assert scores["fast_good"] == scores["slow_good"] == 1.0 and scores["mid"] == 0.75 and scores["wrong"] == 0.0, scores
        best = [k.split("/")[1] for k in c["ladders"]["best"]]
        assert best == ["fast_good", "slow_good", "mid", "half", "wrong"], best
        assert c["models"]["flatiron/fast_good"]["latency_s"] < c["models"]["flatiron/slow_good"]["latency_s"]
        assert {(t, mt, temp) for _, t, mt, temp in s.calls} >= {(0, POLICY["scoring"]["max_tokens"], 0)}
    print("scoring: best = fast_good, slow_good, mid, half, wrong (score desc, then latency); request carries max_tokens and temperature 0")


def test_dead_models_excluded_and_marked():
    with Stub(MIX) as s:
        c, _, _ = refreshed(s, timeout_s=0.5)
        assert c["models"]["flatiron/err500"] == {"alive": False, "score": None, "correct": 0, "total": 8,
                                                  "latency_s": None, "error": "HTTP 500"}, c["models"]["flatiron/err500"]
        assert c["models"]["flatiron/hang"]["alive"] is False and c["models"]["flatiron/hang"]["error"] == "timeout after 0.5 s"
        for name, lad in c["ladders"].items():
            assert "flatiron/err500" not in lad and "flatiron/hang" not in lad, (name, lad)
        assert sum(1 for m, *_ in s.calls if m == "err500") == 1, "a dead model gets no more calls after the first task"
    print("dead: HTTP 500 and timeout models are alive=false with the error text, in no ladder, called once")


def test_ladders_tier_resolution():
    with Stub(MIX) as s:
        c, _, _ = refreshed(s, timeout_s=0.5)
        short = {n: [k.split("/")[1] for k in v] for n, v in c["ladders"].items()}
        assert short["intern"] == ["fast_good", "mid", "slow_good"], short   # fastest, score >= 0.6
        assert short["junior"] == ["fast_good", "mid", "slow_good"], short   # score >= 0.75
        assert short["senior"] == short["principal"] == ["fast_good", "slow_good"], short   # best, >= 0.85
        assert short["super"] == [], short
        assert short["cheapest"] == short["intern"] and short["best"][0] == "fast_good", short
        assert "half" not in short["intern"] and "wrong" not in short["intern"], "min_score filter"
    print("tiers: intern/junior fastest above threshold, senior/principal best above 0.85, super empty, half and wrong filtered")


def test_reasoning_content_is_never_an_answer():
    with Stub({"reasoner": beh(mode="nullcontent", null_task=2), "thinker": beh(mode="think")}) as s:
        c, _, _ = refreshed(s)
        r, t = c["models"]["flatiron/reasoner"], c["models"]["flatiron/thinker"]
        assert (r["correct"], r["score"]) == (7, 0.875), r   # content null counts wrong, reasoning_content ignored
        assert (t["correct"], t["score"]) == (8, 1.0), t     # a leading think block is stripped
    print("reasoning: null content = wrong (reasoning_content ignored); <think> prefix stripped")


def test_auth_header_and_key_resolution():
    with Stub({"m": beh()}) as s:
        refreshed(s)
        assert s.auth and set(s.auth) == {"Bearer sekret"}, s.auth
    with env() as (d, e):
        os.environ["MODELS_TEST_KEY"] = "fromenv"
        try:
            assert models.resolve_key("{env:MODELS_TEST_KEY}") == "fromenv"
        finally:
            del os.environ["MODELS_TEST_KEY"]
        assert models.resolve_key("literal") == "literal"
    print("auth: {file:~/..} key arrives as Bearer on /models and /chat/completions; {env:} and literal resolve")


def test_bad_provider_skipped_on_stderr_without_key():
    bad = {"dead": {"package": models.PACKAGE, "settings": {"baseURL": "http://127.0.0.1:1/v1", "apiKey": "topsecret"}},
           "other": {"package": "something-else", "settings": {"baseURL": "http://127.0.0.1:1/v1"}}}
    with Stub({"m": beh()}) as s:
        c, _, r = refreshed(s, extra_providers=bad)
        assert list(c["models"]) == ["flatiron/m"], c["models"]
        assert "provider dead skipped" in r.stderr and "other" not in r.stderr and "topsecret" not in r.stderr, r.stderr
    print("discovery: unreachable provider skipped on stderr, foreign package ignored, key never printed")


def test_opencode_json_generated():
    with Stub(MIX) as s:
        c, oc, _ = refreshed(s, timeout_s=0.5)
        assert set(oc["providers"]["flatiron"]["models"]) == set(MIX), "every discovered id, dead included"
        for i, m in oc["providers"]["flatiron"]["models"].items():
            assert m == {"name": i, **POLICY["opencode_model_defaults"]}, m
        assert oc["model"] == c["ladders"]["best"][0] == "flatiron/fast_good" and oc["$schema"]
    with Stub({"a": beh(mode="500")}) as s:
        _, oc, _ = refreshed(s)
        assert "model" not in oc and set(oc["providers"]["flatiron"]["models"]) == {"a"}
    print("opencode.json: every id with policy defaults, model = best[0]; no model key when all dead")


def test_refresh_lock_makes_second_refresh_exit():
    with Stub({"m": beh()}) as s, env(s) as (d, e):
        (d / "cache").mkdir()
        with open(d / "cache/refresh.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            r = run(e, "--refresh", timeout=10)  # a blocking lock fails here in 10 s, not in a hang
        assert r.returncode == 0 and not s.calls and not (d / "cache/models.json").exists(), (r, s.calls)
    print("lock: a refresh with the lock held exits 0, makes no request, writes nothing")


def start_stub_nice(d, fifo):
    (d / "bin").mkdir()
    (d / "bin/nice").write_text(f"#!/bin/sh\nprintf '%s ' \"$@\" > {fifo}\n")
    (d / "bin/nice").chmod(0o755)


def session(bad_cache, label):
    with env() as (d, e):
        fifo = d / "spawn.fifo"
        os.mkfifo(fifo)
        start_stub_nice(d, fifo)
        (d / "cache").mkdir()
        if bad_cache is not None:
            (d / "cache/models.json").write_text(bad_cache)
        got = []
        t = threading.Thread(target=lambda: got.append(fifo.read_text()), daemon=True)
        t.start()
        r = run(e)
        t.join(10)  # event: the fake nice writes the FIFO when the hook spawns it
        if t.is_alive():
            open(fifo, "w").close()
        assert got and "-n 19" in got[0] and "models.py --refresh" in got[0], f"{label}: no refresh spawned: {got}"
        assert r.returncode == 0, r.stderr
        lines = r.stdout.splitlines()
        assert lines[0] == "No model scores yet; a background refresh started. Tiers use the paid ladder:", lines
        t = {ln.split(": ")[0]: ln.split(": ")[1] for ln in lines[1:]}
        assert t == {"intern": "haiku, sonnet, opus", "junior": "haiku, sonnet, opus", "senior": "sonnet, opus",
                     "principal": "opus", "super": "opus"}, t
        assert "latency" not in r.stdout and "dead:" not in r.stdout
    print(f"session start ({label}): paid-only ladders, message, refresh spawned detached with nice -n 19")


def test_unusable_cache_prints_paid_ladders_and_spawns():
    old = {"eval_version": 0, "date": "2026-12-08T00:00:00Z", "models": {}, "ladders": {}}
    for bad, label in ((None, "missing"), ("", "empty"), ("not json{", "garbage"), ("[1]", "wrong type"),
                       (json.dumps(old), "old eval_version")):
        session(bad, label)


FIXTURE = {"eval_version": models.EVAL_VERSION, "models": {
    "flatiron/a": {"alive": True, "score": 0.875, "correct": 7, "total": 8, "latency_s": 3.21, "error": None},
    "flatiron/b": {"alive": False, "score": None, "correct": 0, "total": 8, "latency_s": None, "error": "timeout after 60 s"}},
    "ladders": {"intern": ["flatiron/a"], "junior": ["flatiron/a"], "senior": ["flatiron/a"], "principal": ["flatiron/a"],
                "super": [], "best": ["flatiron/a"], "cheapest": ["flatiron/a"]}}


def session_with_cache(date):
    with env() as (d, e):
        (d / "cache").mkdir()
        (d / "cache/models.json").write_text(json.dumps({**FIXTURE, "date": date}))
        r = run(e)
        assert r.returncode == 0, r.stderr
        return r.stdout.splitlines(), (d / "cache/refresh.log").exists()


def test_fresh_cache_prints_ladders_without_refresh():
    out, spawned = session_with_cache(models.now().strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert not spawned and "stale" not in out[0] and "eval 1" in out[0], out
    assert out[1:3] == ["flatiron/a  score 0.88 (7/8)  latency 3.2 s", "flatiron/b  dead: timeout after 60 s"], out
    assert out[3] == "Tier ladders (scored local models, then paid; cheapest first):", out
    assert out[4:] == ["intern: flatiron/a, haiku, sonnet, opus", "junior: flatiron/a, haiku, sonnet, opus",
                       "senior: flatiron/a, sonnet, opus", "principal: flatiron/a, opus", "super: opus"], out
    print("fresh cache: scores, dead line and ladders (local first, then paid from paid_floor); no refresh")


def test_stale_cache_prints_and_spawns():
    with env() as (d, e):
        fifo = d / "spawn.fifo"
        os.mkfifo(fifo)
        start_stub_nice(d, fifo)
        (d / "cache").mkdir()
        (d / "cache/models.json").write_text(json.dumps({**FIXTURE, "date": "2020-01-01T00:00:00Z"}))
        got = []
        t = threading.Thread(target=lambda: got.append(fifo.read_text()), daemon=True)
        t.start()
        r = run(e)
        t.join(10)
        if t.is_alive():
            open(fifo, "w").close()
        assert got and "--refresh" in got[0], got
        assert "(stale; a background refresh started)" in r.stdout.splitlines()[0] and "flatiron/a" in r.stdout, r.stdout
    print("stale cache: still printed, header says stale, refresh spawned")


def test_policy_edit_rewrites_cached_ladders():
    with env() as (d, e):
        (d / "cache").mkdir()
        m = {"alive": True, "correct": 5, "total": 8, "score": 0.625, "latency_s": 0.5, "error": None}
        c = {"eval_version": 1, "date": models.now().strftime("%Y-%m-%dT%H:%M:%SZ"),
             "models": {"flatiron/weak": m}, "ladders": {"intern": ["flatiron/weak"]}}
        (d / "cache/models.json").write_text(json.dumps(c))
        policy = json.loads((d / "policy.json").read_text())
        policy["ladders"]["intern"]["min_score"] = 0.75
        (d / "policy.json").write_text(json.dumps(policy))
        out = run(e).stdout
        assert "intern: haiku, sonnet, opus" in out, out
        assert json.loads((d / "cache/models.json").read_text())["ladders"]["intern"] == []
    print("policy edit: a raised threshold drops a cached rung from the printed and the cached ladder, no probe")


def test_latency_is_median_and_ties_sort_by_key(monkeypatch=None):
    calls = []

    def fake(url, key, body=None, timeout=10):
        calls.append(1)
        if len(calls) == 1:
            time.sleep(0.4)  # one slow task out of 8: the median ignores it, max or mean would not
        return {"choices": [{"message": {"content": "x"}}]}
    orig, models.http_json = models.http_json, fake
    try:
        m = models.score_model({"baseURL": "u", "key": "k"}, "id", {"max_tokens": 1, "timeout_s": 1})
    finally:
        models.http_json = orig
    assert m["alive"] and m["latency_s"] < 0.05, m
    same = {"alive": True, "score": 1.0, "latency_s": 1.0}
    lad = models.build_ladders({"p/b": same, "p/a": same}, {"f": {"min_score": 0, "order": "fastest"},
                                                         "b": {"min_score": 0, "order": "best"}})
    assert lad == {"f": ["p/a", "p/b"], "b": ["p/a", "p/b"]}, lad
    print("latency: median of the task times (one 0.4 s outlier ignored); equal models sort by key in both orders")


def test_outage_keeps_previous_cache():
    with env() as (d, e):
        (d / "cache").mkdir()
        old = '{"eval_version": 1, "models": {}, "ladders": {"intern": ["flatiron/m"]}}\n'
        (d / "cache/models.json").write_text(old)
        (d / "xdg/opencode/opencode.json").write_text(json.dumps({"providers": {"flatiron": {
            "package": models.PACKAGE, "settings": {"baseURL": "http://127.0.0.1:1/v1", "apiKey": "k"}}}}))
        r = run(e, "--refresh")
        assert r.returncode == 1 and "cache kept" in r.stderr, (r.returncode, r.stderr)
        assert (d / "cache/models.json").read_text() == old and not (d / "cache/opencode.json").exists()
    print("outage: no provider listed models, refresh exits 1 and leaves the previous cache untouched")


def test_shipped_policy_loads_in_hermes_router():
    import importlib.machinery
    import importlib.util
    path = ROOT / "skills/tiered-subagent-dispatch/scripts/hermes-dispatch-route"
    loader = importlib.machinery.SourceFileLoader("hdr", str(path))
    r = importlib.util.module_from_spec(importlib.util.spec_from_loader("hdr", loader))
    loader.exec_module(r)
    r.ROUTING_FILE = models.routing_file()
    cfg = r.routing()  # raises RoutingFileError without rank/routes
    assert cfg["rank"] == {} and all(v == [] for v in cfg["routes"].values()), cfg["routes"]
    print("policy: the shipped json loads in the Hermes router, with empty rank and routes (no model ids)")


def test_session_start_exits_zero_on_broken_policy():
    with env() as (d, e):
        (d / "policy.json").write_text("garbage")
        assert run(e).returncode == 0
    print("session start: exit 0 even with an unreadable policy file")


if __name__ == "__main__":
    n = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            n += 1
    print(f"test_models: PASS ({n} tests)")

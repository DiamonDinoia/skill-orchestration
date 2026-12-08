"""Tests of scripts/models.py against a stub gateway (http.server in a thread). No network.

Runs standalone (python3 tests/test_models.py) and under pytest. Each test prints what it proved.
"""
import contextlib
import fcntl
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterable
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts/models.py"
_spec = importlib.util.spec_from_file_location("orch_models", SCRIPT)
assert _spec and _spec.loader
models = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(models)

N = len(models.EVAL)
HARD = [i for i, (*_, hard) in enumerate(models.EVAL) if hard]
ANSWERS = ["1591", "30", "BLUE", "2,3,5,7,11", "5", "31", '{"n": 9}', "Saturday",
           "40", "-3 -1 1", "600", '{"name": "Ana", "age": 31, "city": "Oslo", "cats": 2}', "7", "anaNAb"]
BY_PROMPT = {p: i for i, (p, *_) in enumerate(models.EVAL)}
POLICY = json.loads(models.routing_file().read_text())
OLD = "2020-01-01T00:00:00Z"


def test_eval_control():  # control: the stub answers pass the real patterns, the code answers equal the executed output
    assert models.EVAL_VERSION == 2 and N == 14 and len(HARD) == 6 and len(ANSWERS) == N
    python = 0
    for (prompt, pat, _), a in zip(models.EVAL, ANSWERS):
        assert re.fullmatch(pat, a), (a, pat)
        assert not re.fullmatch(pat, "no idea"), pat
        if prompt.startswith(models.PY):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                exec(prompt[len(models.PY):], {})
            out = buf.getvalue().strip()
            assert re.fullmatch(pat, out) and out == a, (prompt, out, a)
            python += 1
    assert python == 5, python
    c_pat = next(pat for prompt, pat, _ in models.EVAL if prompt.startswith(models.C))
    # hand-checked (and compiled with gcc once): C truncates toward zero, so -7/2 = -3, -7%2 = -1, 7%-3 = 1
    assert re.fullmatch(c_pat, "-3 -1 1") and not re.fullmatch(c_pat, "-4 1 1"), c_pat
    print(f"eval control: {N} tasks ({len(HARD)} hard); stub answers fullmatch; {python} Python tasks equal their executed output; C task hand-checked")


# mode: normal, 500, hang, nullcontent, think; right = indexes of the tasks answered correctly;
# null_tasks get content None (even index) or "" (odd); late_tasks answer after the client timeout
def beh(right: Iterable[int] | None = None, sleep=0.0, mode="normal", null_tasks=(), late_tasks=()):
    return {"right": set(range(N) if right is None else right), "sleep": sleep, "mode": mode,
            "null_tasks": set(null_tasks), "late_tasks": set(late_tasks)}


class Stub:
    def __init__(self, behaviours, key="sekret"):
        self.behaviours, self.key = behaviours, key
        self.auth, self.calls = [], []
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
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
                time.sleep(b["sleep"] + (1.0 if task in b["late_tasks"] else 0))
                if b["mode"] == "500":
                    return self.reply({"error": "boom"}, 500)
                if b["mode"] == "hang":
                    return self.reply({"choices": []})  # arrives after the client timeout
                answer = ANSWERS[task] if task in b["right"] else "no idea"
                msg = {"content": answer}
                if b["mode"] == "nullcontent" and task in b["null_tasks"]:
                    msg = {"content": None if task % 2 == 0 else "", "reasoning_content": ANSWERS[task]}
                if b["mode"] == "think":
                    msg = {"content": f"<think>\nhmm {ANSWERS[(task + 1) % N]}\n</think>\n\n{answer}\n"}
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
def env(stub=None, timeout_s=5, extra_providers=None, routing=None, scoring=None):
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
        policy["scoring"].update(scoring or {})
        (d / "policy.json").write_text(json.dumps(policy))
        e = {**os.environ, "HOME": str(d), "XDG_CONFIG_HOME": str(d / "xdg"), "ORCHESTRATION_CACHE_DIR": str(d / "cache"),
             "ORCHESTRATION_ROUTING_FILE": str(d / "policy.json"), "PATH": str(d / "bin") + os.pathsep + os.environ["PATH"]}
        yield d, e


def run(e, *args, timeout=120):
    r = subprocess.run([sys.executable, str(SCRIPT), *args], env=e, capture_output=True, text=True, timeout=timeout)
    return r


def refreshed(stub, previous=None, **kw):
    """(models.json, opencode.json, refresh.log text) of one refresh; previous seeds the cache before it."""
    with env(stub, **kw) as (d, e):
        if previous is not None:
            seed(d, previous)
        r = run(e, "--refresh")
        assert r.returncode == 0, r.stderr
        return (json.loads((d / "cache/models.json").read_text()), json.loads((d / "cache/opencode.json").read_text()),
                (d / "cache/refresh.log").read_text())


def entry(score, hard, date, latency=1.0):
    return {"alive": True, "score": score, "hard_score": hard, "correct": round(score * N), "total": N,
            "latency_s": latency, "error": None, "status": "scored", "date": date}


def seed(d, entries, date="2021-06-01T00:00:00Z"):  # differs from the entry dates (OLD)
    (d / "cache").mkdir(exist_ok=True)
    (d / "cache/models.json").write_text(json.dumps({"eval_version": models.EVAL_VERSION, "date": date,
                                                     "models": entries, "ladders": {}}))


MIX = {"fast_good": beh(), "slow_good": beh(sleep=0.1), "nearhard": beh(right=set(range(N)) - {HARD[-1]}, sleep=0.02),
       "mid": beh(right=range(11), sleep=0.03), "half": beh(right=range(7)), "wrong": beh(right=[]),
       "err500": beh(mode="500"), "hang": beh(mode="hang", sleep=1.5)}


def short(lad):
    return [k.split("/")[1] for k in lad]


def test_scoring_ranks_good_fast_above_wrong_and_slow():
    with Stub(MIX) as s:
        c, _, _ = refreshed(s, timeout_s=0.5)
        scores = {k.split("/")[1]: v["score"] for k, v in c["models"].items()}
        assert scores["fast_good"] == scores["slow_good"] == 1.0 and scores["mid"] == 11 / N and scores["wrong"] == 0.0, scores
        hard = {k.split("/")[1]: v["hard_score"] for k, v in c["models"].items()}
        assert hard["fast_good"] == 1.0 and hard["nearhard"] == 5 / 6 and hard["mid"] == 0.5 and hard["wrong"] == 0.0, hard
        assert short(c["ladders"]["best"]) == ["fast_good", "slow_good", "nearhard", "mid", "half", "wrong"], c["ladders"]["best"]
        assert c["models"]["flatiron/fast_good"]["latency_s"] < c["models"]["flatiron/slow_good"]["latency_s"]
        assert {(t, mt, temp) for _, t, mt, temp in s.calls} >= {(0, POLICY["scoring"]["max_tokens"], 0)}
        assert c["ttl_hours"] == POLICY["scoring"]["ttl_hours"] and c["eval_version"] == models.EVAL_VERSION
    print("scoring: best = fast_good, slow_good, nearhard, mid, half, wrong; hard_score per model; ttl_hours written; max_tokens and temperature 0 sent")


def test_dead_models_excluded_and_marked():
    with Stub(MIX) as s:
        c, _, _ = refreshed(s, timeout_s=0.5)
        e = c["models"]["flatiron/err500"]
        assert {k: e[k] for k in ("alive", "score", "hard_score", "correct", "total", "latency_s", "error", "status")} == {
            "alive": False, "score": None, "hard_score": None, "correct": 0, "total": N, "latency_s": None,
            "error": "HTTP 500", "status": "dead"}, e
        assert c["models"]["flatiron/hang"]["alive"] is False and c["models"]["flatiron/hang"]["error"] == "timeout after 0.5 s"
        for name, lad in c["ladders"].items():
            assert "flatiron/err500" not in lad and "flatiron/hang" not in lad, (name, lad)
        assert sum(1 for m, *_ in s.calls if m == "err500") == 1, "a dead model gets no more calls after the first task"
    print("dead: HTTP 500 and timeout models are alive=false, status dead, with the error text, in no ladder, called once")


def test_ladders_tier_resolution():
    with Stub(MIX) as s:
        c, _, _ = refreshed(s, timeout_s=0.5)
        lad = {n: short(v) for n, v in c["ladders"].items()}
        assert lad["intern"] == lad["junior"] == ["mid", "nearhard", "slow_good", "fast_good"], lad   # weakest first, score >= 0.75
        assert lad["senior"] == ["nearhard", "slow_good", "fast_good"], lad       # weakest first, >= 0.85, no hard floor
        assert lad["principal"] == ["slow_good", "fast_good"], lad                # >= 0.85 and hard_score 1.0; equal scores: slower first
        assert lad["super"] == [], lad
        assert lad["cheapest"] == lad["intern"] and lad["best"][0] == "fast_good", lad
        assert "half" not in lad["intern"] and "wrong" not in lad["intern"], "min_score filter"
    print("tiers: weakest qualifying first; intern/junior above 0.75, senior above 0.85, principal also needs hard_score 1.0 (nearhard drops), super empty; best is the reverse")


def test_min_hard_score_filters_ladder():
    rule = {"min_score": 0.5, "min_hard_score": 1.0, "order": "best"}
    ms = {"a": {**entry(0.9, 1.0, OLD)}, "b": {**entry(0.99, 0.5, OLD)}, "c": {**entry(0.9, None, OLD)}}
    assert models.build_ladders(ms, {"p": rule, "q": {"min_score": 0.5, "order": "best"}}) == {"p": ["a"], "q": ["b", "a", "c"]}
    print("min_hard_score: a rule with it drops lower and missing hard scores; a rule without it keeps all")


def test_reasoning_content_is_never_an_answer():
    nulls = {"reasoner": beh(mode="nullcontent", null_tasks={2, 3}), "thinker": beh(mode="think")}
    with Stub(nulls) as s:
        c, _, _ = refreshed(s)
        r, t = c["models"]["flatiron/reasoner"], c["models"]["flatiron/thinker"]
        assert (r["correct"], r["score"]) == (N - 2, (N - 2) / N), r   # content None and "" count wrong, reasoning_content ignored
        assert r["alive"] and r["error"] == f"empty content on 2/{N} tasks", r
        assert (t["correct"], t["score"], t["error"]) == (N, 1.0, None), t     # a leading think block is stripped
    print("reasoning: null and empty content = wrong and recorded as 'empty content on k/N tasks'; reasoning_content ignored; <think> prefix stripped")


def test_two_consecutive_timeouts_stop_scoring():
    with Stub({"stops": beh(late_tasks={1, 2}), "recovers": beh(late_tasks={1, 3, 5})}) as s:
        c, _, _ = refreshed(s, timeout_s=0.3)
        m = c["models"]["flatiron/stops"]
        assert m["alive"] and m["correct"] == 1 and m["total"] == N and m["error"] == "stopped after 2 consecutive timeouts", m
        assert [t for mod, t, *_ in s.calls if mod == "stops"] == [0, 1, 2], "no call after the second timeout"
        r = c["models"]["flatiron/recovers"]
        assert r["error"] is None and r["correct"] == N - 3, r
        assert [t for mod, t, *_ in s.calls if mod == "recovers"] == list(range(N)), "isolated timeouts do not stop the run"
    print("timeouts: two in a row stop the model (3 calls, error says so); isolated timeouts only count wrong (14 calls)")


def test_scoring_order_never_measured_then_oldest():
    prev = {"flatiron/a": entry(0.9, 1.0, "2022-01-01T00:00:00Z"), "flatiron/b": entry(0.9, 1.0, "2021-01-01T00:00:00Z"),
            "flatiron/c": {**entry(0.9, 1.0, OLD), "date": None}}
    with Stub({k: beh() for k in "abcd"}) as s:
        refreshed(s, previous=prev)
        order = list(dict.fromkeys(m for m, *_ in s.calls))
    assert order == ["c", "d", "b", "a"], order
    print("order: never measured (c without a date, d with no entry) first, then the oldest measurement (b 2021, a 2022)")


def test_budget_rotation_reaches_every_model():
    with Stub({"x": beh(sleep=0.1), "y": beh(sleep=0.1)}) as s, env(s, scoring={"budget_s": 2.0}) as (d, e):
        assert run(e, "--refresh").returncode == 0
        first = json.loads((d / "cache/models.json").read_text())["models"]
        assert run(e, "--refresh").returncode == 0
        second = json.loads((d / "cache/models.json").read_text())["models"]
    assert [first[f"flatiron/{k}"]["status"] for k in "xy"] == ["scored", "unscored"], first
    assert second["flatiron/y"]["status"] == "scored" and second["flatiron/x"]["score"] == 1.0, second
    print("budget: a 2 s budget scores x then cuts y; the next refresh scores y first, x keeps its score")


def test_budget_is_a_hard_cap():
    prev = {"flatiron/slow": entry(0.9, 1.0, OLD, 0.5)}
    with Stub({"slow": beh(sleep=3.0)}) as s, env(s, timeout_s=60, scoring={"budget_s": 1.0}) as (d, e):
        seed(d, prev)
        t0 = time.monotonic()
        assert run(e, "--refresh").returncode == 0
        wall = time.monotonic() - t0
        m = json.loads((d / "cache/models.json").read_text())["models"]["flatiron/slow"]
    assert wall < 2.5, f"refresh took {wall:.1f} s with a 1 s budget"
    assert (m["status"], m["score"], m["date"]) == ("unscored", 0.9, OLD), m
    print(f"budget: a 3 s task under a 1 s budget ends the refresh in {wall:.1f} s; the model keeps its old score, not dead")


def test_failed_listing_keeps_previous_entries_stale():
    prev = {"other/z": entry(0.9, 1.0, OLD, 0.4), "flatiron/gone": entry(0.8, 0.5, OLD)}
    bad = {"other": {"package": models.PACKAGE, "settings": {"baseURL": "http://127.0.0.1:1/v1", "apiKey": "k"}}}
    with Stub({"m": beh()}) as s:
        c, oc, _ = refreshed(s, previous=prev, extra_providers=bad)
        z = c["models"]["other/z"]
        assert (z["status"], z["alive"], z["score"], z["date"]) == ("stale", True, 0.9, OLD), z
        assert "other/z" in c["ladders"]["best"] and "other/z" in c["ladders"]["principal"], c["ladders"]
        assert "flatiron/gone" not in c["models"], "a listed provider that dropped a model drops its entry"
        assert c["models"]["flatiron/m"]["status"] == "scored" and "z" in oc["providers"]["other"]["models"], oc
    print("stale: a provider that fails to list keeps its previous entries (status stale, old date, still in ladders and opencode.json)")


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


def test_bad_provider_skipped_in_log_without_key():
    bad = {"dead": {"package": models.PACKAGE, "settings": {"baseURL": "http://127.0.0.1:1/v1", "apiKey": "topsecret"}},
           "other": {"package": "something-else", "settings": {"baseURL": "http://127.0.0.1:1/v1"}}}
    with Stub({"m": beh()}) as s:
        c, _, log = refreshed(s, extra_providers=bad)
        assert list(c["models"]) == ["flatiron/m"], c["models"]
        assert "provider dead skipped" in log and "other" not in log and "topsecret" not in log, log
    print("discovery: unreachable provider skipped in refresh.log, foreign package ignored, key never printed")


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
        (d / "cache/refresh.log").write_text("previous log\n")
        with open(d / "cache/refresh.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            r = run(e, "--refresh", timeout=10)  # a blocking lock fails here in 10 s, not in a hang
        assert r.returncode == 0 and not s.calls and not (d / "cache/models.json").exists(), (r, s.calls)
        assert (d / "cache/refresh.log").read_text() == "previous log\n", "the log is opened only after the lock is held"
    print("lock: a refresh with the lock held exits 0, makes no request, writes nothing, leaves refresh.log alone")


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


FIXTURE = {"eval_version": models.EVAL_VERSION, "providers": [], "models": {
    "flatiron/a": {"alive": True, "score": 0.875, "hard_score": 1.0, "correct": 7, "total": 8, "latency_s": 3.21, "error": None},
    "flatiron/b": {"alive": False, "score": None, "correct": 0, "total": 8, "latency_s": None, "error": "timeout after 60 s"}},
    "ladders": {"intern": ["flatiron/a"], "junior": ["flatiron/a"], "senior": ["flatiron/a"], "principal": ["flatiron/a"],
                "super": [], "best": ["flatiron/a"], "cheapest": ["flatiron/a"]}}


def session_inproc(e):
    """Run the hook in this process with start_refresh recorded: (stdout lines, spawn count). No race, so a negative is sound."""
    spawned, out = [], io.StringIO()
    with mock.patch.dict(os.environ, e), mock.patch.object(models, "start_refresh", lambda c: spawned.append(c)):
        with contextlib.redirect_stdout(out):
            assert models.session_start() == 0
    return out.getvalue().splitlines(), len(spawned)


def session_with_cache(date, fixture=FIXTURE, stamp_age_min=None):
    with env() as (d, e):
        (d / "cache").mkdir()
        (d / "cache/models.json").write_text(json.dumps({**fixture, "date": date}))
        if stamp_age_min is not None:
            stamp = d / "cache/refresh.failed"
            stamp.touch()
            os.utime(stamp, (time.time() - stamp_age_min * 60,) * 2)
        return session_inproc(e)


def test_fresh_cache_prints_ladders_without_refresh():
    out, spawned = session_with_cache(models.now().strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert spawned == 0 and "stale" not in out[0] and f"eval {models.EVAL_VERSION}" in out[0], out
    assert out[1:3] == ["flatiron/a  score 0.88 (7/8)  latency 3.2 s", "flatiron/b  dead: timeout after 60 s"], out
    assert out[3] == "Tier ladders (scored local models weakest first, then paid; escalate on failure):", out
    assert out[4:] == ["intern: flatiron/a, haiku, sonnet, opus", "junior: flatiron/a, haiku, sonnet, opus",
                       "senior: flatiron/a, sonnet, opus", "principal: flatiron/a, opus", "super: opus"], out
    print("fresh cache: scores, dead line and ladders (local first, then paid from paid_floor); no refresh")


def test_table_prints_error_status_notes():
    fx = {**FIXTURE, "models": {
        "p/empty": {**entry(0.8, 1.0, OLD), "error": f"empty content on 3/{N} tasks"},
        "p/stale": {**entry(0.9, 1.0, OLD), "status": "stale"},
        "p/unscored": {**entry(0.9, 1.0, OLD), "status": "unscored"},
        "p/never": {**entry(0.9, 1.0, OLD), "alive": False, "score": None, "latency_s": None, "status": "unscored",
                    "error": "not scored: budget of 600 s used up"}}}
    out, _ = session_with_cache(models.now().strftime("%Y-%m-%dT%H:%M:%SZ"), fx)
    assert out[1:5] == [f"p/empty  score 0.80 (11/14)  latency 1.0 s  [empty content on 3/{N} tasks]",
                        "p/never  unscored: not scored: budget of 600 s used up",
                        "p/stale  score 0.90 (13/14)  latency 1.0 s  [stale]",
                        "p/unscored  score 0.90 (13/14)  latency 1.0 s  [unscored]"], out
    print("table: an empty-content error, stale and unscored status print next to the score; a never-scored model prints unscored")


def test_stale_cache_prints_and_spawns():
    with env() as (d, e):
        fifo = d / "spawn.fifo"
        os.mkfifo(fifo)
        start_stub_nice(d, fifo)
        (d / "cache").mkdir()
        (d / "cache/models.json").write_text(json.dumps({**FIXTURE, "date": OLD}))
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


def test_failed_refresh_backs_off_spawn():
    retry = POLICY["scoring"]["retry_minutes"]
    assert retry == 30
    assert session_with_cache(OLD)[1] == 1, "control: a stale cache with no stamp spawns"
    assert session_with_cache(OLD, stamp_age_min=retry - 5)[1] == 0, "a young failure stamp blocks the spawn"
    assert session_with_cache(OLD, stamp_age_min=retry + 5)[1] == 1, "an old failure stamp does not"
    out, _ = session_with_cache(OLD, stamp_age_min=1)
    assert "flatiron/a" in out[1], "the stale cache still prints during the backoff"
    assert "last refresh failed" in out[0] and "refresh started" not in out[0], out[0]
    print("backoff: a stale cache spawns without a stamp and after 35 min, not within 25 min of a failed refresh")


def test_spawn_failure_text_and_empty_ladder_warning():
    old = (models.now() - models.dt.timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with env() as (d, e):
        (d / "cache").mkdir()
        (d / "cache/models.json").write_text(json.dumps({**FIXTURE, "date": old}))

        def boom(cache):
            raise OSError("no nice")
        out = io.StringIO()
        with mock.patch.dict(os.environ, e), mock.patch.object(models, "start_refresh", boom), contextlib.redirect_stdout(out):
            assert models.session_start() == 0
        head = out.getvalue().splitlines()[0]
        assert "refresh could not start: no nice" in head and "last refresh failed" not in head, head
    weak = {**FIXTURE, "models": {"flatiron/a": {**FIXTURE["models"]["flatiron/a"], "score": 0.5}}}
    out, _ = session_with_cache(models.now().strftime("%Y-%m-%dT%H:%M:%SZ"), weak)
    assert any(ln.startswith("warning: no scored model qualifies") for ln in out), out
    out, _ = session_with_cache(models.now().strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert not any(ln.startswith("warning:") for ln in out), "control: a qualifying model prints no warning"
    print("session start: a failed spawn says the refresh could not start; empty tier ladders print a warning")


def test_failure_stamp_before_the_lock():
    with env() as (d, e):
        (d / "cache").mkdir()
        (d / "cache/refresh.lock").mkdir()  # open() of the lock fails before any lock is held
        r = run(e, "--refresh")
        assert r.returncode == 1 and (d / "cache/refresh.failed").exists(), (r.returncode, r.stderr)
    print("refresh: a failure before the lock (lock file unopenable) still leaves refresh.failed")


def test_unscored_cache_goes_stale_after_retry_minutes():
    retry = POLICY["scoring"]["retry_minutes"]
    fx = json.loads(json.dumps(FIXTURE))
    first = next(iter(fx["models"]))
    fx["models"][first]["status"] = "unscored"
    age = lambda minutes: (models.now() - models.dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert session_with_cache(age(retry + 5), fx)[1] == 1, "an unscored model makes the cache stale after retry_minutes"
    assert session_with_cache(age(retry - 5), fx)[1] == 0, "but not before"
    assert session_with_cache(age(retry + 5))[1] == 0, "control: a fully scored cache waits for ttl_hours"
    print("budget overrun: a cache with an unscored model refreshes after retry_minutes, a complete one after ttl_hours")


def test_spawner_detaches_all_streams():
    with env() as (d, e), mock.patch.object(models.subprocess, "Popen") as popen:
        models.start_refresh(d / "cache")
        kw = popen.call_args.kwargs
        assert kw["start_new_session"] and kw["stdin"] == kw["stdout"] == kw["stderr"] == subprocess.DEVNULL, kw
        assert not (d / "cache/refresh.log").exists(), "the spawner opens no log"
    print("spawner: stdin, stdout and stderr are DEVNULL, session detached, no refresh.log created")


def test_failed_refresh_stamp_set_and_cleared():
    with Stub({"m": beh()}) as s, env(s) as (d, e):
        stamp = d / "cache/refresh.failed"
        (d / "policy.json").write_text("garbage")
        r = run(e, "--refresh")
        assert r.returncode == 1 and stamp.exists(), (r.returncode, r.stderr)
        assert "JSONDecodeError" in (d / "cache/refresh.log").read_text(), "an exception is logged in refresh.log"
        stamp.unlink()
        (d / "xdg/opencode/opencode.json").write_text(json.dumps({"providers": {"flatiron": {
            "package": models.PACKAGE, "settings": {"baseURL": "http://127.0.0.1:1/v1", "apiKey": "k"}}}}))
        (d / "policy.json").write_text(json.dumps(POLICY))
        assert run(e, "--refresh").returncode == 1 and stamp.exists(), "no provider listed also leaves the stamp"
        (d / "xdg/opencode/opencode.json").write_text(json.dumps({"providers": {"flatiron": {
            "package": models.PACKAGE, "settings": {"baseURL": s.url, "apiKey": "k"}}}}))
        assert run(e, "--refresh").returncode == 0 and not stamp.exists(), "a success removes the stamp"
    print("failure stamp: a policy exception and an empty listing touch refresh.failed; a good refresh removes it")


def test_latency_is_median_and_ties_sort_by_key(monkeypatch=None):
    calls = []

    def fake(url, key, body=None, timeout=10):
        calls.append(1)
        if len(calls) == 1:
            time.sleep(0.4)  # one slow task out of 14: the median ignores it, max or mean would not
        return {"choices": [{"message": {"content": "x"}}]}
    orig, models.http_json = models.http_json, fake
    try:
        m = models.score_model({"baseURL": "u", "key": "k"}, "id", {"max_tokens": 1, "timeout_s": 1})
    finally:
        models.http_json = orig
    assert m["alive"] and m["latency_s"] < 0.05, m
    same = {"alive": True, "score": 1.0, "latency_s": 1.0}
    lad = models.build_ladders({"p/b": same, "p/a": same}, {"f": {"min_score": 0, "order": "weakest"},
                                                         "b": {"min_score": 0, "order": "best"}})
    assert lad == {"f": ["p/a", "p/b"], "b": ["p/b", "p/a"]}, lad
    print("latency: median of the task times (one 0.4 s outlier ignored); equal models sort by key, best is the exact reverse")


def test_outage_keeps_previous_cache():
    with env() as (d, e):
        (d / "cache").mkdir()
        old = '{"eval_version": 1, "models": {}, "ladders": {"intern": ["flatiron/m"]}}\n'
        (d / "cache/models.json").write_text(old)
        (d / "xdg/opencode/opencode.json").write_text(json.dumps({"providers": {"flatiron": {
            "package": models.PACKAGE, "settings": {"baseURL": "http://127.0.0.1:1/v1", "apiKey": "k"}}}}))
        r = run(e, "--refresh")
        assert r.returncode == 1 and "cache kept" in (d / "cache/refresh.log").read_text(), (r.returncode, r.stderr)
        assert (d / "cache/models.json").read_text() == old and not (d / "cache/opencode.json").exists()
    print("outage: no provider listed models, refresh exits 1 and leaves the previous cache untouched")


def test_generated_provider_is_self_contained_and_keyless():
    with Stub({"m": beh()}) as s:
        _, oc, _ = refreshed(s)
    p = oc["providers"]["flatiron"]
    assert p["package"] == models.PACKAGE and p["settings"] == {"baseURL": s.url, "apiKey": "{file:~/key.txt}"}, p
    assert "sekret" not in json.dumps(oc), "the resolved key never reaches the generated file"
    print("opencode.json: each provider carries its package and settings with the {file:} reference, never the key")


def test_one_provider_per_base_url():
    with Stub({"m": beh()}) as s:
        dup = {"another": {"package": models.PACKAGE, "settings": {"baseURL": s.url + "/", "apiKey": "{file:~/key.txt}"}}}
        c, oc, log = refreshed(s, extra_providers=dup)
        calls = len(s.calls)
    assert sorted(c["models"]) == ["another/m"] and list(oc["providers"]) == ["another"], (sorted(c["models"]), list(oc["providers"]))
    assert calls == len(models.EVAL), calls
    assert "provider flatiron skipped: same baseURL as another" in log, log
    assert c["providers"] == [f"another={s.url}"], c["providers"]
    print("discovery: two providers on one baseURL give one provider, one eval run, a log line, and the cache signature")


def test_cache_from_other_providers_is_replaced():
    fx = {**FIXTURE, "providers": ["kimi-k3=https://gw/v1"]}
    out, spawned = session_with_cache(models.now().strftime("%Y-%m-%dT%H:%M:%SZ"), fx)
    assert spawned == 1 and out[0].startswith("No model scores yet"), out
    out, spawned = session_with_cache(models.now().strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert spawned == 0, "control: a cache built from the current providers is kept"
    print("session start: a cache built from other opencode providers counts as missing and starts a refresh")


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

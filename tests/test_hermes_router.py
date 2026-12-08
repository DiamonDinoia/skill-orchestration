"""Hermes router reads rank, routes and tier_floor from the scored models.json (standalone and pytest)."""
import atexit, contextlib, io, json, os, shutil, sys, tempfile
import importlib.util
from importlib.machinery import SourceFileLoader
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills/tiered-subagent-dispatch/scripts/hermes-dispatch-route"
SHIPPED = ROOT / "skills/tiered-subagent-dispatch/references/flatiron-routing.json"
A, B, C = "org/Strong-A", "org/Mid-B", "org/Weak-C"   # best order: A strongest
LADDERS = {"intern": [C, B, A], "junior": [C, B, A], "senior": [B, A], "principal": [A], "super": [],
           "best": [A, B, C], "cheapest": [C, B]}
TMP = Path(tempfile.mkdtemp(prefix="hermes-router-test-"))
atexit.register(shutil.rmtree, TMP, True)
CACHE = TMP / "cache"
CACHE.mkdir()
shutil.copy(SHIPPED, TMP / "routing.json")
os.environ.update(HERMES_HOME=str(TMP / "home"), ORCHESTRATION_CACHE_DIR=str(CACHE),
                  HERMES_DISPATCH_ROUTING_FILE=str(TMP / "routing.json"))   # before load: ROUTING_FILE is set at import
_loader = SourceFileLoader("hermes_dispatch_route", str(SCRIPT))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
assert _spec and _spec.loader
router = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(router)


def write_models(ladders=LADDERS):
    (CACHE / "models.json").write_text(json.dumps({"ladders": {t: [f"flatiron/{m}" for m in v] for t, v in ladders.items()}}))


def pick_tier(tier):
    router.flatiron_status = lambda refresh=False: {m: {"ok": True} for m in (A, B, C)}
    router._latest_soft = lambda: {"haiku": "claude-haiku-9", "sonnet": "claude-sonnet-9", "opus": "claude-opus-9"}
    r = router.pick("code", tier, [], False)
    return r["provider"], r["model"]


def test_overlay_picks_scored_rung():
    write_models()
    got = {t: pick_tier(t) for t in ("intern", "senior", "principal", "super")}
    assert got["intern"] == ("flatiron", C), got
    assert got["senior"] == ("flatiron", B), got
    assert got["principal"] == ("flatiron", A), got
    assert got["super"][0] != "flatiron", got
    print("proved: models.json ladders give intern=C, senior=B, principal=A as first rung; super starts paid", got)


def test_warning_without_models_json():
    (CACHE / "models.json").unlink(missing_ok=True)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        router.routing()
    assert "models.py" in err.getvalue() and "--refresh" in err.getvalue(), err.getvalue()
    print("proved: no models.json and empty rank print the refresh command on stderr:", err.getvalue().strip())


def test_shipped_json_loads():
    for present in (True, False):
        write_models() if present else (CACHE / "models.json").unlink(missing_ok=True)
        with contextlib.redirect_stderr(io.StringIO()):
            cfg = router.routing()
        assert isinstance(cfg["rank"], dict) and isinstance(cfg["routes"], dict)
    write_models()
    assert router.routing()["rank"] == {A: 3, B: 2, C: 1}
    print("proved: the shipped json loads with and without models.json; rank {A:3,B:2,C:1}")


def test_sync_idle_with_scored_cache():
    write_models()
    called = []
    router.sync_rank = lambda *a: called.append("rank")
    router.sync_features = lambda *a: called.append("features")
    router._sync_new_ids({}, ["org/New-D"])
    assert not called, called
    router.__dict__.pop("sync_rank"), router.__dict__.pop("sync_features")
    print("proved: _sync_new_ids leaves rank sync idle while models.json is in use")


def test_three_consumers_agree_weakest_first():
    """models.json ladders, the SessionStart table and the router pick one order, weakest qualifying first."""
    import subprocess
    sys.path.insert(0, str(ROOT / "scripts"))
    import models
    policy = json.loads(SHIPPED.read_text())
    e = lambda s, h, lat: {"alive": True, "score": s, "hard_score": h, "latency_s": lat, "correct": 0, "total": 14, "error": None}
    ms = {"flatiron/" + A: e(0.9, 1.0, 3.0), "flatiron/" + B: e(0.93, 0.83, 1.0), "flatiron/" + C: e(0.8, 1.0, 0.5),
          "flatiron/org/Fast-Hard-Fail": e(0.96, 0.5, 0.2)}
    lad = models.build_ladders(ms, policy["ladders"])
    want = {"intern": [C, A, B, "org/Fast-Hard-Fail"], "senior": [A, B, "org/Fast-Hard-Fail"], "principal": [A]}
    for t, w in want.items():
        assert [k.split("/", 1)[1] for k in lad[t]] == w, (t, lad[t])
    (CACHE / "models.json").write_text(json.dumps({"eval_version": models.EVAL_VERSION, "date": models.now().strftime(
        "%Y-%m-%dT%H:%M:%SZ"), "ttl_hours": 24, "models": ms, "ladders": lad}))
    out = subprocess.run([sys.executable, str(ROOT / "scripts/models.py")], capture_output=True, text=True,
                         env={**os.environ, "ORCHESTRATION_ROUTING_FILE": str(SHIPPED)}).stdout
    table = {ln.split(": ")[0]: [x for x in ln.split(": ")[1].split(", ") if "/" in x] for ln in out.splitlines()
             if ln.split(":")[0] in ("intern", "junior", "senior", "principal", "super")}
    router.flatiron_status = lambda refresh=False: {k.split("/", 1)[1]: {"ok": True} for k in ms}
    router._latest_soft = lambda: {}
    for t in ("intern", "junior", "senior", "principal", "super"):
        stripped = [k.split("/", 1)[1] for k in lad[t]]
        routed = [m for p, m, _ in router.ladder(tier=t) if p == "flatiron"]
        assert table[t] == lad[t] and routed == stripped, (t, lad[t], table[t], routed)
    print("proved: models.json, SessionStart and the router give one weakest-first order per tier;"
          " principal drops Fast-Hard-Fail, which ranks above its floor model A")


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            try:
                fn()
            except Exception as e:
                fails += 1
                print(f"FAIL {name}: {type(e).__name__}: {e}")
    print("test_hermes_router", "FAIL" if fails else "OK")
    sys.exit(bool(fails))

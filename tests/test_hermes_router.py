"""Hermes router reads rank, routes and tier_floor from the scored models.json (standalone and pytest)."""
import atexit, contextlib, datetime, io, json, os, shutil, sys, tempfile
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
        "%Y-%m-%dT%H:%M:%SZ"), "ttl_hours": 24, "providers": [], "models": ms, "ladders": lad}))
    out = subprocess.run([sys.executable, str(ROOT / "scripts/models.py")], capture_output=True, text=True,
                         env={**os.environ, "ORCHESTRATION_ROUTING_FILE": str(SHIPPED),
                              "XDG_CONFIG_HOME": str(TMP / "no-config")}).stdout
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


def pick_full(tier, doc):
    """pick() result with models.json = doc (None: no file)."""
    (CACHE / "models.json").unlink(missing_ok=True)
    if doc is not None:
        (CACHE / "models.json").write_text(json.dumps(doc))
    router.flatiron_status = lambda refresh=False: {m: {"ok": True} for m in (A, B, C)}
    router._latest_soft = lambda: {"haiku": "claude-haiku-9", "sonnet": "claude-sonnet-9", "opus": "claude-opus-9"}
    with contextlib.redirect_stderr(io.StringIO()):
        return router.pick("code", tier, [], False)


def doc(ladders=LADDERS, **kw):
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    base = {"eval_version": json.loads(SHIPPED.read_text())["scoring"]["eval_version"], "date": now, "ttl_hours": 24,
            "ladders": {t: [f"flatiron/{m}" for m in v] for t, v in ladders.items()}}
    return {**base, **kw}


def test_provider_filter():
    d = doc()
    d["ladders"]["intern"] = [f"other/{C}", f"flatiron/{B}", f"other/{A}"]
    (CACHE / "models.json").write_text(json.dumps(d))
    assert router.scored_ladders()["intern"] == [B]
    r = pick_full("intern", d)
    assert (r["provider"], r["model"]) == ("flatiron", B) and "scores" not in r, r
    print("proved: scored_ladders keeps flatiron keys only; other/<id> twins are ignored, intern first rung", r["model"])


def test_missing_cache_falls_back_paid():
    r = pick_full("intern", None)
    assert r["provider"] != "flatiron" and r["fallback"] == "paid", r
    assert r["scores"] == r["fallback_reason"] == "no scored models.json", r
    print("proved: missing models.json gives fallback paid and the reason in the pick JSON", r["fallback_reason"])


def test_mismatch_and_old_cache_usable_and_flagged():
    r = pick_full("intern", doc(eval_version=99))
    assert (r["provider"], r["model"]) == ("flatiron", C) and "eval_version 99, expected" in r["scores"], r
    assert "fallback" not in r, r
    old = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r = pick_full("intern", doc(date=old))
    assert (r["provider"], r["model"]) == ("flatiron", C) and r["scores"] == "models.json is 60 h old", r
    r = pick_full("intern", doc(date=(datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=47)).strftime("%Y-%m-%dT%H:%M:%SZ")))
    assert "scores" not in r, r
    print("proved: eval mismatch and a cache over 2 x ttl_hours stay usable and are flagged; 47 h is not old")


def test_empty_tier_ladders_fall_back_paid():
    r = pick_full("senior", doc({t: [] for t in LADDERS}))
    assert r["provider"] != "flatiron" and r["fallback"] == "paid", r
    assert r["scores"] == r["fallback_reason"] == "models.json has empty tier ladders", r
    r = pick_full("senior", doc({**LADDERS, "senior": []}))   # one empty tier: no cache note, tier reason
    assert r["fallback_reason"] == "no healthy scored local model for this tier" and "scores" not in r, r
    print("proved: empty tier ladders give fallback paid with the reason; one empty tier gets the tier reason")


def test_super_never_falls_back():
    for d in (None, doc(), doc({t: [] for t in LADDERS})):
        r = pick_full("super", d)
        assert "fallback" not in r and "fallback_reason" not in r, r
    print("proved: super carries no fallback key in any cache state")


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

#!/usr/bin/env python3
"""Score the gateway models and print the tier ladders at session start.

No args (SessionStart hook): read the cache, print the scores and the ladders, exit 0.
A missing, stale or old cache starts a detached `--refresh`; the hook never waits.
A failed refresh leaves refresh.failed, and no refresh starts for scoring.retry_minutes.
--refresh: list the models of every openai-compatible provider in the opencode config,
run the fixed eval on each, and write models.json and opencode.json to the cache dir.
It logs to refresh.log. scoring.budget_s caps the wall-clock time of one refresh.
Cache dir: $ORCHESTRATION_CACHE_DIR or ~/.cache/orchestration.
Policy (thresholds, timeouts, paid ladder): references/flatiron-routing.json, or
$ORCHESTRATION_ROUTING_FILE.
"""
import datetime as dt
import fcntl
import json
import os
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

EVAL_VERSION = 2  # bump whenever a task changes
PACKAGE = "@opencode/ai/providers/openai-compatible"
TIERS = ("intern", "junior", "senior", "principal", "super")
PY = "What does this Python code print? Reply with the output only.\n"
C = "What does this C code print? Reply with the output only.\n"
EVAL = [  # (prompt, fullmatch regex, hard)
    ("Compute 37*43. Reply with the number only.", r"1591\.?", False),
    (PY + "print(sum(i*i for i in range(5)))", r"30", False),
    ("Reply with exactly the word BLUE in uppercase and nothing else.", r"BLUE", False),
    ("List the first five prime numbers, separated by commas with no spaces. Reply with the list only.", r"2,3,5,7,11", False),
    ("A bat and a ball cost 110 cents in total. The bat costs 100 cents more than the ball. "
     "How many cents does the ball cost? Reply with the number only.", r"5", False),
    (PY + "x = [3, 1, 2]\nx.sort()\nprint(x[-1] * 10 + x[0])", r"31", False),
    ('Reply with only a JSON object that has one key "n" whose value is the number of letters in the word '
     '"orchestra". No code fence.', r'\{\s*"n"\s*:\s*9\s*\}', False),
    ("Today is Wednesday. Which day of the week is it 10 days from today? Reply with the day name only.", r"(?i)saturday\.?", False),
    # hard: closure over a loop variable
    (PY + "fs = []\nfor i in range(3):\n    fs.append(lambda: i * 10)\nprint(fs[0]() + fs[1]())", r"40", True),
    # hard: C truncating division and modulo
    (C + '#include <stdio.h>\nint main(void) {\n    int a = -7, b = 2;\n    printf("%d %d %d\\n", a / b, a % b, 7 % -3);\n'
         "    return 0;\n}", r"-3\s+-1\s+1", True),
    # hard: multi-step unit conversion (54 km/h = 15 m/s)
    ("A car drives at a constant 54 km/h for 40 seconds. How many meters does it travel? Reply with the number only.",
     r"600(\.0+)?", True),
    # hard: strict JSON extraction, key order and types
    ("Text: \"Ana (31) lives in Oslo and owns 2 cats.\"\nReply with only a JSON object whose keys come in this order: "
     'name (string), age (integer), city (string), cats (integer). No code fence.',
     r'\{\s*"name"\s*:\s*"Ana"\s*,\s*"age"\s*:\s*31\s*,\s*"city"\s*:\s*"Oslo"\s*,\s*"cats"\s*:\s*2\s*\}', True),
    # hard: off-by-one loop count
    (PY + "i, c = 1, 0\nwhile i <= 100:\n    i *= 2\n    c += 1\nprint(c)", r"7", True),
    # hard: string method then reversed slice
    (PY + 'print("banana".replace("an", "AN", 1)[::-1])', r"anaNAb", True),
]


def routing_file():
    default = Path(__file__).resolve().parent.parent / "skills/tiered-subagent-dispatch/references/flatiron-routing.json"
    return Path(os.environ.get("ORCHESTRATION_ROUTING_FILE") or default)


def cache_dir():
    return Path(os.environ.get("ORCHESTRATION_CACHE_DIR") or Path.home() / ".cache" / "orchestration")


def now():
    return dt.datetime.now(dt.timezone.utc)


def write_atomic(path, obj):
    tmp = path.with_name(path.name + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(obj, indent=1) + "\n")
    os.replace(tmp, path)


# ---- discovery

def resolve_key(raw):
    m = re.fullmatch(r"\{(file|env):(.*)\}", raw or "")
    if not m:
        return raw or ""
    if m[1] == "env":
        return os.environ.get(m[2], "")
    path = m[2]
    return Path(path.replace("~", str(Path.home()), 1) if path.startswith("~/") else path).read_text().strip()


def http_json(url, key, body=None, timeout=10):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                                 data=None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def config_providers():
    """{name: provider entry without models} of the openai-compatible providers in the opencode config,
    one per baseURL (the first wins): two names for one endpoint would score every model twice."""
    cfg_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    try:
        providers = json.loads((cfg_home / "opencode" / "opencode.json").read_text()).get("providers") or {}
    except (OSError, ValueError, AttributeError) as e:
        print(f"models: opencode config unreadable: {e}", file=sys.stderr)
        return {}
    out, seen = {}, {}
    for name, p in providers.items():
        s = p.get("settings") or {}
        if p.get("package") != PACKAGE or not s.get("baseURL"):
            continue
        url = s["baseURL"].rstrip("/")
        if url in seen:
            print(f"models: provider {name} skipped: same baseURL as {seen[url]}", file=sys.stderr)
            continue
        seen[url] = name
        out[name] = {k: v for k, v in p.items() if k != "models"}
    return out


def provider_signature(providers):
    """The provider names and endpoints a cache was built from; a change makes the cache stale."""
    return sorted(f"{n}={p['settings']['baseURL'].rstrip('/')}" for n, p in providers.items())


def discover(providers):
    """({provider: {"baseURL", "key", "ids"}} for each listable provider of config_providers(), names of the providers that failed)."""
    out, failed = {}, []
    for name, p in providers.items():
        s = p["settings"]
        try:
            key = resolve_key(s.get("apiKey"))
            ids = [m["id"] for m in http_json(s["baseURL"].rstrip("/") + "/models", key)["data"]]
        except Exception as e:  # one broken provider must not hide the others
            print(f"models: provider {name} skipped: {type(e).__name__}: {e}", file=sys.stderr)
            failed.append(name)
            continue
        out[name] = {"baseURL": s["baseURL"].rstrip("/"), "key": key, "ids": ids}
    return out, failed


# ---- scoring

def is_timeout(e):
    return isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError)


def error_text(e, timeout):
    if is_timeout(e):
        return f"timeout after {timeout:g} s"
    if isinstance(e, urllib.error.HTTPError):
        return f"HTTP {e.code}"
    if isinstance(e, (ValueError, KeyError, IndexError, TypeError)):
        return "non-JSON or malformed body"
    return str(e)


def score_model(prov, model_id, scoring, deadline=float("inf")):
    """Run the eval on one model. A first-task error marks it dead; a later error counts the task wrong.
    Two consecutive timeouts stop the run: the rest of the tasks count wrong. Each call waits at most
    until the deadline (time.monotonic()); a run the deadline cuts short returns None (not scored)."""
    n, n_hard = len(EVAL), sum(h for *_, h in EVAL)
    correct = hard_correct = empty = streak = 0
    times, notes = [], []
    for i, (prompt, pattern, hard) in enumerate(EVAL):
        body = {"model": model_id, "messages": [{"role": "user", "content": prompt}],
                "max_tokens": scoring["max_tokens"], "temperature": 0}
        timeout = min(scoring["timeout_s"], deadline - time.monotonic())
        if timeout <= 0:
            return None
        t0 = dt.datetime.now()
        try:
            msg = http_json(prov["baseURL"] + "/chat/completions", prov["key"], body, timeout)["choices"][0]["message"]
        except Exception as e:
            if is_timeout(e) and timeout < scoring["timeout_s"]:
                return None  # the budget, not the model, ran out
            if i == 0:
                return {"alive": False, "score": None, "hard_score": None, "correct": 0, "total": n, "latency_s": None,
                        "error": error_text(e, scoring["timeout_s"]), "status": "dead"}
            streak = streak + 1 if is_timeout(e) else 0
            if streak == 2:
                notes.append("stopped after 2 consecutive timeouts")
                break
            continue
        streak = 0
        times.append((dt.datetime.now() - t0).total_seconds())
        ans = msg.get("content")  # never reasoning_content
        ans = re.sub(r"^\s*<think>.*?</think>", "", ans, flags=re.S).strip() if isinstance(ans, str) else ""
        empty += not ans
        ok = re.fullmatch(pattern, ans) is not None
        correct += ok
        hard_correct += ok and hard
    if empty:
        notes.append(f"empty content on {empty}/{n} tasks")
    return {"alive": True, "score": correct / n, "hard_score": hard_correct / n_hard, "correct": correct, "total": n,
            "latency_s": round(statistics.median(times), 3), "error": "; ".join(notes) or None, "status": "scored"}


def strength(km):
    """The one strength order of every ladder: score, then hard_score, then lower latency, then key."""
    k, m = km
    return (m["score"], m.get("hard_score") or 0, -(m["latency_s"] or 0), k)


def build_ladders(models, rules):
    """Alive models with score >= min_score (and hard_score >= min_hard_score when set). Order "weakest"
    (the tiers: escalate on failure) is ascending strength; only order "best" is descending.
    SessionStart, fi-run.sh and the Hermes router all read these lists. A null rule is an empty ladder."""
    out = {}
    for name, rule in rules.items():
        alive = sorted(((k, m) for k, m in models.items() if m["alive"] and rule and m["score"] >= rule["min_score"]
                        and (m.get("hard_score") or 0) >= rule.get("min_hard_score", 0)), key=strength,
                       reverse=bool(rule) and rule["order"] == "best")
        out[name] = [k for k, _ in alive]
    return out


def priority(prev):
    """Scoring order key: never measured first (no entry or no date), then the oldest measurement."""
    date = (prev or {}).get("date")
    return (date is not None, date or "")


def kept(prev, status, reason, date):
    """The previous entry under a new status, or a dead one with no date (never measured) when there is none."""
    if prev:
        return {**prev, "status": status, "date": prev.get("date", date)}
    return {"alive": False, "score": None, "hard_score": None, "correct": 0, "total": len(EVAL), "latency_s": None,
            "error": reason, "status": status, "date": None}


def score_all(cache, policy):
    scoring = policy["scoring"]
    defs = config_providers()
    providers, failed = discover(defs)
    if not providers:  # a gateway outage must not replace good scores with an empty list
        print("models: no provider listed models; cache kept", file=sys.stderr)
        return 1
    prev, _ = load_cache(cache / "models.json", policy["scoring"], None)
    prev_models, prev_date = (prev["models"], prev["date"]) if prev else ({}, None)
    stamp, start = now().strftime("%Y-%m-%dT%H:%M:%SZ"), time.monotonic()
    models, oc_models = {}, {}
    for name, prov in providers.items():  # the full provider entry: the generated file works without the global one
        oc_models[name] = {**defs[name], "models": {i: {"name": i, **policy["opencode_model_defaults"]} for i in prov["ids"]}}
    todo = [(f"{name}/{i}", prov, i) for name, prov in providers.items() for i in prov["ids"]]
    todo.sort(key=lambda t: priority(prev_models.get(t[0])) + (t[0],))
    deadline = start + scoring["budget_s"]
    for key, prov, i in todo:  # never scored first, then the oldest score: refreshes in a row reach every model
        m = score_model(prov, i, scoring, deadline)
        models[key] = ({**m, "date": stamp} if m else
                       kept(prev_models.get(key), "unscored", f"not scored: budget of {scoring['budget_s']:g} s used up", prev_date))
    for key, m in prev_models.items():
        name, _, i = key.partition("/")
        if name in failed:
            models[key] = kept(m, "stale", f"provider {name} did not list models", prev_date)
            oc_models.setdefault(name, {**defs[name], "models": {}})["models"][i] = {"name": i, **policy["opencode_model_defaults"]}
    ladders = build_ladders(models, policy["ladders"])
    write_atomic(cache / "models.json", {"eval_version": EVAL_VERSION, "date": stamp, "ttl_hours": scoring["ttl_hours"],
                                         "providers": provider_signature(defs), "models": models, "ladders": ladders})
    oc = {"$schema": "https://opencode.ai/config.json", "providers": oc_models}
    if ladders["best"]:
        oc["model"] = ladders["best"][0]
    write_atomic(cache / "opencode.json", oc)
    return 0


def refresh():
    """Score under the lock. The log is refresh.log, opened after the lock is held. A failure leaves refresh.failed."""
    cache = cache_dir()
    try:
        cache.mkdir(parents=True, exist_ok=True)
        with open(cache / "refresh.lock", "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 0  # another refresh runs
            sys.stderr = open(cache / "refresh.log", "w", buffering=1)  # the last refresh only
            rc = score_all(cache, json.loads(routing_file().read_text()))
    except Exception as e:
        print(f"models: {type(e).__name__}: {e}", file=sys.stderr)
        rc = 1
    try:
        if rc:
            (cache / "refresh.failed").touch()
        else:
            (cache / "refresh.failed").unlink(missing_ok=True)
    except OSError as e:
        print(f"models: failure stamp not written: {e}", file=sys.stderr)
    return rc


# ---- session start

def load_cache(path, scoring, signature):
    """(cache, stale). cache is None when the file is missing, garbage or from another eval version.
    A cache with an unscored model (budget overrun) is stale after retry_minutes, not after ttl_hours.
    A cache built from other opencode providers than signature (None: no check) is None: its ids do not resolve."""
    try:
        c = json.loads(path.read_text())
        assert c["eval_version"] == EVAL_VERSION and isinstance(c["models"], dict) and isinstance(c["ladders"], dict)
        assert signature is None or c.get("providers") == signature
        age = now() - dt.datetime.strptime(c["date"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except (OSError, ValueError, KeyError, TypeError, AssertionError):
        return None, True
    unscored = any(m.get("status") == "unscored" for m in c["models"].values())
    return c, age > (dt.timedelta(minutes=scoring["retry_minutes"]) if unscored else dt.timedelta(hours=scoring["ttl_hours"]))


def start_refresh(cache):
    cache.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(["nice", "-n", "19", sys.executable, str(Path(__file__).resolve()), "--refresh"],
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def backing_off(cache, retry_minutes):
    """True while the stamp of a failed refresh is younger than retry_minutes."""
    try:
        return time.time() - (cache / "refresh.failed").stat().st_mtime < retry_minutes * 60
    except OSError:
        return False


def tier_line(tier, local, policy):
    paid = policy["paid_ladder"]
    rungs = [k for k in local] + paid[paid.index(policy["paid_floor"][tier]):]
    return f"{tier}: " + ", ".join(rungs)


def model_line(k, m):
    status = m.get("status")
    if not m["alive"]:
        return f"{k}  {'unscored' if status == 'unscored' else 'dead'}: {m['error']}"
    notes = [x for x in (status if status in ("unscored", "stale") else None, m["error"]) if x]
    return (f"{k}  score {m['score']:.2f} ({m['correct']}/{m['total']})  latency {m['latency_s']:.1f} s"
            + (f"  [{'; '.join(notes)}]" if notes else ""))


def render(c, stale, why, path, policy):
    if c is None:
        head = [f"No model scores yet; {why}. Tiers use the paid ladder:"]
        c = {"models": {}, "ladders": {}}
    else:
        head = [f"Model scores (eval {EVAL_VERSION}, {c['date']}, {path})" + (f" (stale; {why})" if stale else "") + ":"]
        for k, m in sorted(c["models"].items()):
            head.append(model_line(k, m))
        if not any(c["ladders"].get(t) for t in TIERS):
            head.append("warning: no scored model qualifies for any tier; every tier uses the paid ladder")
        head.append("Tier ladders (scored local models weakest first, then paid; escalate on failure):")
    return "\n".join(head + [tier_line(t, c["ladders"].get(t) or [], policy) for t in TIERS])


def session_start():
    policy = json.loads(routing_file().read_text())
    path = cache_dir() / "models.json"
    c, stale = load_cache(path, policy["scoring"], provider_signature(config_providers()))
    why = "the last refresh failed; the next try waits for retry_minutes"
    if stale and not backing_off(cache_dir(), policy["scoring"]["retry_minutes"]):
        try:
            start_refresh(cache_dir())
            why = "a background refresh started"
        except OSError as e:
            why = f"the refresh could not start: {e}"
            print(f"models: refresh not started: {e}", file=sys.stderr)
    if c is not None and c["ladders"] != (ladders := build_ladders(c["models"], policy["ladders"])):
        c["ladders"] = ladders  # a policy edit takes effect without new probe calls
        write_atomic(path, c)
    print(render(c, stale, why, path, policy))
    return 0


def main():
    try:
        return refresh() if "--refresh" in sys.argv else session_start()
    except Exception as e:  # a session hook never fails
        print(f"models: {type(e).__name__}: {e}", file=sys.stderr)
        return 0 if "--refresh" not in sys.argv else 1


if __name__ == "__main__":
    sys.exit(main())

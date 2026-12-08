#!/usr/bin/env python3
"""Score the gateway models and print the tier ladders at session start.

No args (SessionStart hook): read the cache, print the scores and the ladders, exit 0.
A missing, stale or old cache starts a detached `--refresh`; the hook never waits.
--refresh: list the models of every openai-compatible provider in the opencode config,
run the fixed eval on each, and write models.json and opencode.json to the cache dir.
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
import urllib.error
import urllib.request
from pathlib import Path

EVAL_VERSION = 1  # bump whenever a task changes
PACKAGE = "@opencode/ai/providers/openai-compatible"
TIERS = ("intern", "junior", "senior", "principal", "super")
EVAL = [  # (prompt, fullmatch regex)
    ("Compute 37*43. Reply with the number only.", r"1591\.?"),
    ("What does this Python code print? Reply with the output only.\nprint(sum(i*i for i in range(5)))", r"30"),
    ("Reply with exactly the word BLUE in uppercase and nothing else.", r"BLUE"),
    ("List the first five prime numbers, separated by commas with no spaces. Reply with the list only.", r"2,3,5,7,11"),
    ("A bat and a ball cost 110 cents in total. The bat costs 100 cents more than the ball. "
     "How many cents does the ball cost? Reply with the number only.", r"5"),
    ("What does this Python code print? Reply with the output only.\nx = [3, 1, 2]\nx.sort()\nprint(x[-1] * 10 + x[0])", r"31"),
    ('Reply with only a JSON object that has one key "n" whose value is the number of letters in the word '
     '"orchestra". No code fence.', r'\{\s*"n"\s*:\s*9\s*\}'),
    ("Today is Wednesday. Which day of the week is it 10 days from today? Reply with the day name only.", r"(?i)saturday\.?"),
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


def discover():
    """{provider: {"baseURL", "key", "ids"}} for each listable openai-compatible provider."""
    cfg_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    try:
        providers = json.loads((cfg_home / "opencode" / "opencode.json").read_text()).get("providers") or {}
    except (OSError, ValueError, AttributeError) as e:
        print(f"models: opencode config unreadable: {e}", file=sys.stderr)
        return {}
    out = {}
    for name, p in providers.items():
        s = p.get("settings") or {}
        if p.get("package") != PACKAGE or not s.get("baseURL"):
            continue
        try:
            key = resolve_key(s.get("apiKey"))
            ids = [m["id"] for m in http_json(s["baseURL"].rstrip("/") + "/models", key)["data"]]
        except Exception as e:  # one broken provider must not hide the others
            print(f"models: provider {name} skipped: {type(e).__name__}: {e}", file=sys.stderr)
            continue
        out[name] = {"baseURL": s["baseURL"].rstrip("/"), "key": key, "ids": ids}
    return out


# ---- scoring

def error_text(e, timeout):
    if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
        return f"timeout after {timeout:g} s"
    if isinstance(e, urllib.error.HTTPError):
        return f"HTTP {e.code}"
    if isinstance(e, (ValueError, KeyError, IndexError, TypeError)):
        return "non-JSON or malformed body"
    return str(e)


def score_model(prov, model_id, scoring):
    """Run the eval on one model. A first-task error marks it dead; a later error counts the task wrong."""
    correct, times = 0, []
    for i, (prompt, pattern) in enumerate(EVAL):
        body = {"model": model_id, "messages": [{"role": "user", "content": prompt}],
                "max_tokens": scoring["max_tokens"], "temperature": 0}
        t0 = dt.datetime.now()
        try:
            msg = http_json(prov["baseURL"] + "/chat/completions", prov["key"], body, scoring["timeout_s"])["choices"][0]["message"]
        except Exception as e:
            if i == 0:
                return {"alive": False, "score": None, "correct": 0, "total": len(EVAL), "latency_s": None,
                        "error": error_text(e, scoring["timeout_s"])}
            continue
        times.append((dt.datetime.now() - t0).total_seconds())
        ans = msg.get("content")  # never reasoning_content
        if isinstance(ans, str):
            ans = re.sub(r"^\s*<think>.*?</think>", "", ans, flags=re.S).strip()
            correct += re.fullmatch(pattern, ans) is not None
    return {"alive": True, "score": correct / len(EVAL), "correct": correct, "total": len(EVAL),
            "latency_s": round(statistics.median(times), 3), "error": None}


def build_ladders(models, rules):
    """Alive models with score >= min_score, sorted by the rule's order. A null rule is an empty ladder."""
    out = {}
    for name, rule in rules.items():
        alive = [(k, m) for k, m in models.items() if m["alive"] and rule and m["score"] >= rule["min_score"]]
        if rule and rule["order"] == "fastest":
            alive.sort(key=lambda km: (km[1]["latency_s"], -km[1]["score"], km[0]))
        else:
            alive.sort(key=lambda km: (-km[1]["score"], km[1]["latency_s"] or 0, km[0]))
        out[name] = [k for k, _ in alive]
    return out


def refresh():
    cache = cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    with open(cache / "refresh.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0  # another refresh runs
        policy = json.loads(routing_file().read_text())
        providers = discover()
        if not providers:  # a gateway outage must not replace good scores with an empty list
            print("models: no provider listed models; cache kept", file=sys.stderr)
            return 1
        models, oc_models = {}, {}
        for name, prov in providers.items():
            oc_models[name] = {"models": {i: {"name": i, **policy["opencode_model_defaults"]} for i in prov["ids"]}}
            for i in prov["ids"]:
                models[f"{name}/{i}"] = score_model(prov, i, policy["scoring"])
        ladders = build_ladders(models, policy["ladders"])
        write_atomic(cache / "models.json", {"eval_version": EVAL_VERSION, "date": now().strftime("%Y-%m-%dT%H:%M:%SZ"),
                                             "models": models, "ladders": ladders})
        oc = {"$schema": "https://opencode.ai/config.json", "providers": oc_models}
        if ladders["best"]:
            oc["model"] = ladders["best"][0]
        write_atomic(cache / "opencode.json", oc)
    return 0


# ---- session start

def load_cache(path, ttl_hours):
    """(cache, stale). cache is None when the file is missing, garbage or from another eval version."""
    try:
        c = json.loads(path.read_text())
        assert c["eval_version"] == EVAL_VERSION and isinstance(c["models"], dict) and isinstance(c["ladders"], dict)
        age = now() - dt.datetime.strptime(c["date"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except (OSError, ValueError, KeyError, TypeError, AssertionError):
        return None, True
    return c, age > dt.timedelta(hours=ttl_hours)


def start_refresh(cache):
    cache.mkdir(parents=True, exist_ok=True)
    log = open(cache / "refresh.log", "w")  # the last refresh only
    subprocess.Popen(["nice", "-n", "19", sys.executable, str(Path(__file__).resolve()), "--refresh"],
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=log, stderr=log)


def tier_line(tier, local, policy):
    paid = policy["paid_ladder"]
    rungs = [k for k in local] + paid[paid.index(policy["paid_floor"][tier]):]
    return f"{tier}: " + ", ".join(rungs)


def render(c, stale, path, policy):
    if c is None:
        head = ["No model scores yet; a background refresh started. Tiers use the paid ladder:"]
        c = {"models": {}, "ladders": {}}
    else:
        head = [f"Model scores (eval {EVAL_VERSION}, {c['date']}, {path})" + (" (stale; a background refresh started)" if stale else "") + ":"]
        for k, m in sorted(c["models"].items()):
            head.append(f"{k}  score {m['score']:.2f} ({m['correct']}/{m['total']})  latency {m['latency_s']:.1f} s"
                        if m["alive"] else f"{k}  dead: {m['error']}")
        head.append("Tier ladders (scored local models, then paid; cheapest first):")
    return "\n".join(head + [tier_line(t, c["ladders"].get(t) or [], policy) for t in TIERS])


def session_start():
    policy = json.loads(routing_file().read_text())
    path = cache_dir() / "models.json"
    c, stale = load_cache(path, policy["scoring"]["ttl_hours"])
    if stale:
        try:
            start_refresh(cache_dir())
        except OSError as e:
            print(f"models: refresh not started: {e}", file=sys.stderr)
    if c is not None and c["ladders"] != (ladders := build_ladders(c["models"], policy["ladders"])):
        c["ladders"] = ladders  # a policy edit takes effect without new probe calls
        write_atomic(path, c)
    print(render(c, stale, path, policy))
    return 0


def main():
    try:
        return refresh() if "--refresh" in sys.argv else session_start()
    except Exception as e:  # a session hook never fails
        print(f"models: {type(e).__name__}: {e}", file=sys.stderr)
        return 0 if "--refresh" not in sys.argv else 1


if __name__ == "__main__":
    sys.exit(main())

# Changelog

## 2.5.1 - 2026-12-08
- Opencode: the generated `opencode.json` copies each provider's full entry. The key stays a `{file:}` reference, never the key itself.
- Discovery: discovery keeps one provider for each baseURL.
- Cache: `models.json` records its source providers. A changed opencode config makes SessionStart treat the cache as missing.
- Version fields are 2.5.1 in every manifest and skill.

## 2.5.0 - 2026-12-08
- Models: `scripts/models.py` discovers models from the providers and scores them with a 14-task eval (6 hard). Scores are cached and refresh in the background.
- Routing: `flatiron-routing.json` holds policy only (score thresholds). It holds no model ids.
- Ladders: SessionStart, `fi-run.sh` and the Hermes router use one ladder order, weakest qualifying model first.
- Hermes: the router reads `models.json` and marks a paid fallback in its output.
- Opencode: `models.py` generates the opencode config.
- Refresh: the refresh has a budget and a backoff. It keeps old scores and flags them stale when a refresh fails.
- Version fields are 2.5.0 in every manifest and skill.

## 2.4.0 - 2026-12-08
- Dispatch: `flatiron-routing.json` is the only tier ladder.
- Dispatch: a child splits its unit only onto a strictly cheaper tier or a flatiron relay. Depth follows the harness limit.
- Reports: a child report has at most 5 lines: status, artifact paths, counts, blockers.
- Docs: `skills/manager/references/claude-code-binding.md` is the Claude Code binding reference.
- Session: the SessionStart hook prints each tier ladder filtered to the discovered models. With no discovered model, it prints the unfiltered ladders.
- Hooks: the SubagentStart hook adds no context for `fi-*` relays. Relays have Bash only and cannot dispatch.
- Rules: the team and manager rules are fixed.
- Tests: test fixes, and `tests/test_hooks.py` covers the hooks.
- Version fields are 2.4.0 in every manifest and skill.

## 2.3.9
- Docs: routing-mechanics.md records the 2026-12-01 pin pitfall. A down top-ranked pin with no flatiron rung above it moves to the tier's paid floor. The rule: check model health with `hermes-dispatch-route models` before a pin, or dispatch by tier with no pin. An empty `"paid_ladder"` keeps auto ladders off paid models; an explicit paid pin still resolves.
- Version fields are 2.3.9 in every manifest and skill.

## 2.3.8
- Dispatch: Mistral-Large stays off the routing ladder ("ladder": false), so tier picks never land on it without a pin.
- Version fields are 2.3.8 in every manifest and skill.

## 2.3.7
- Dispatch: the flatiron routing uses gpt-6.2-sol for the retired gpt-6.1-sol id, which stays only in the delegate_task pin_model note. GLM-5.3 is removed from the rank and the routes, and the probe dates of Kimi-K3, MiMo-V2.6-Pro-MOPD and Qwen3.8-27B-FP8 are 2026-11-13.
- Version fields are 2.3.7 in every manifest and skill.

## 2.3.6
- Rules: the manager wakes on a `[ASYNC DELEGATION CHECKPOINT]` notice every `delegation.checkpoint_minutes` (default 30, 0 off). On each notice it dispatches one intern inspector per running child in parallel, steers a first violation, stops a defying child, and respawns it with the leftover state plus one do-not line. The full ladder is `skills/manager/references/supervision.md`.
- Docs: the checkpoint notice is sent by a local patch to the harness, not a core setting; it is live only after a gateway restart.
- Version fields are 2.3.6 in every manifest and skill.

## 2.3.5
- Rules: a web search or web fetch step runs on a Haiku child. The child writes verbatim excerpts with their URLs to a scratch file and does no analysis. A flatiron child reads that file and does the analysis.
- Dispatch: the `sync` ranker runs on the resolved Haiku id. It is the one documented exception to the web research split: one Haiku child both searches and ranks. With no live Haiku id the ranker does not run.
- Landing: after a PASS the run pushes the branch, makes its CI green, then fast-forwards the default branch to the branch tip. No pull request. The branch is deleted after the default-branch CI is green.
- Docs: `tests/test_docs.py` pins the ranker exception sentence in the Web research split bullet.
- Version fields are 2.3.5 in every manifest and skill.

## 2.3.4
- Dispatch: `tier_floor` and `paid_floor` set each tier's local floor and paid floor. A null local floor starts the ladder at the paid floor.
- Dispatch: when no healthy local model at or above the tier floor fits, the local rungs start at the strongest healthy local model below it.
- Dispatch: only the ledger verdict `failed` counts toward the drop. The verdicts missed-defects, blocked and interrupted never count.
- Dispatch: the router drops every rung stronger than the caller model. A pin above the cap and an exhausted capped ladder return blocked. Sol is exempt as a reviewer.
- Tiers: `super` is an Opus team and runs only after principal fails. `dag.py` escalates a failed principal node to super.
- Teams: principal and super run as teams of 3 children, marked by `team_size` in `lanes` and `assign`. The manager skill holds the dispatch rule.
- Health: when the 60 s probe sees the served list change, the router ranks the new ids at once. `lanes` and `assign` gain `--refresh`.
- Dispatch: the ledger drop reads the last 3 counted rows of one kind, not a lifetime count. A later success clears the drop.
- Dispatch: auto-sync diagnostics go to stderr; the stdout of `pick`, `lanes` and `assign` holds only the JSON result.
- Dispatch: discovery and auto-sync run before the ladder reads the routing config, so one dispatch sees a newly ranked model.
- Health: a new model joins the rank map only after its features probe succeeds. A failed probe leaves it out and retries next cycle; the selftest rejects a rank with no features entry.
- Dispatch: the caller cap compares paid families in the one strength order Qwen < GLM < MiMo < Kimi-K3 < Haiku < Sonnet < Opus, never in the enabled `paid_ladder` order.
- Tiers: principal carries skills brainstorm, agent-comms, team and manager. The SKILL.md and routing-mechanics.md tables and the built-in defaults match the data.
- Documented limits: core `ROUTE_KEYS` drops the plugin's `team_size` route key. Team dispatch is a manager rule driven by router `lanes` and `assign` output, so `team_size` there is what matters.
- Version fields are 2.3.4 in every manifest and skill.

## 2.3.3
- Dispatch: a pin overrides the local tier floor. `lanes --pin MODEL` and the plugin `pin_model` chain continue at every healthy fitting local rung above MODEL, then the paid rungs from the tier's paid floor; a paid pin continues at the paid rungs after MODEL in `paid_ladder` order. `pick --pin` and `assign --pin` stay exactly MODEL.
- Dispatch: the tier floor is `tier_floor[TIER]` first (its model must rank), then the legacy `tiers[TIER].min_rank`, then the intern floor; a missing or unknown tier takes the intern floor directly.

## 2.3.2
- Dispatch: the pick follows the global rank map. Every task starts at the cheapest healthy local model with its needs and moves up the map, then to the paid ladder cheapest first. The kind and the tier set the filters and the effort, never the model.
- Dispatch: `--pin` gives pick, assign and lanes exactly the pinned model; `lanes --pin` adds the rungs above it. A paid discovery failure keeps fitting local rungs usable and drops the paid rungs with one warning.
- Docs: tests/test_docs.py rejects the three retired routing rules and fails loud when one comes back.
- Version fields are 2.3.2 in every manifest and skill.

## 2.3.1
- Dispatch: `--pin` resolves the provider from the id itself and obeys `--failed` and `--needs`; a malformed caller id exits non-zero, and an empty exact `features` entry wins over the family entry.
- Version fields are 2.3.1 in every manifest and skill.

## 2.3.0
- Dispatch: per-task routing fields (`pin_model`, `needs`) and multi-model recon in the manager brief.
- Manager: Sol is the permanent final reviewer; the tier-review ladder is dropped and a waiter-turn rule takes its place.
- Paid models run only through an explicit pin, after flatiron fails; they are never the default.
- Version fields are 2.3.0 in every manifest and skill.

## 2.2.2
- Routing: sync fallbacks stay in the quota-free pool (flatiron-only); unknown reasoning effort names warn and fall back instead of crashing.

## 2.2.1
- Routing: reasoning effort rounds down to the highest accepted level at or below the request; it never rises above it.

## 2.2.0
- The manager runs no commands; every manager command routes to a child, and waits go to the intern tier.
- `dag.py` defaults an untiered node to intern and escalates it to junior.
- `hermes-dispatch-route` defaults `pick` and `lanes` to the intern tier.
- `flatiron-routing.json`: prefer=cheapest tiers carry their lane model; `Qwen/Qwen3.8-27B-FP8` enters routes.code last, so the junior tier pins the cheapest code lane.
- Version fields are 2.2.0 in every manifest and skill.

## 2.1.0
- Install is agent-led: `INSTALL.md` detects the environment, asks one batched question round with detected defaults, shows the plan, waits for approval, acts, verifies and reports.
- The install links all six skills into OpenCode and Hermes. OpenCode keeps the link route even though its CLI has a `plugin` subcommand.
- No backups in the install. An occupied target stops the run and the report names the path.
- `install-opencode.sh` is gone; its missing sixth skill and missing `--help` go with it.
- Update and uninstall sections: `git pull` in the clone or the marketplace update; remove only links that resolve into the clone.
- Tests: `tests/test_docs.py` pins every install rule and fails when a rule is removed. `test/install.sh` walks the link steps in the container.
- Version fields are 2.1.0 in every manifest and skill.

## 2.0.0

- Round budget: one build, one review, at most one fix round, one re-check of the fixed findings only (rules T1-T6 in skill `manager`, SKILL.md). Then ship with documented limits or ask the user.
- Parallel fan-out starts every independent unit at once (rule P1). Quota-free children have no provider concurrency cap.
- Divide and conquer splits a unit until each leaf fits the cheapest tier that can pass its check (rule D1).
- The manager core is short and its references load on trigger. `AGENTS.md` and the rule copies carry only the core (fixes the 113 KB per-session load).
- `dag.py` adds `add` and `plan`, defaults a missing `tier` to `senior`, and reports every graph error at once.
- Tests: `test/test-dag.sh` covers the graph rules. `test/run.sh` runs it with the pi-extension tests and a generated-copy sync check.
- Script fixes in `tiered-subagent-dispatch`: the routing selftest, the lane assigner and the pin checks.

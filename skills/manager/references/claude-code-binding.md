Load this file when the harness is Claude Code.

# Claude Code binding

The skills use Hermes tool names. Claude Code uses these names.

| Skill term | Claude Code |
|------------|-------------|
| `delegate_task` | `Agent` with `subagent_type` |
| tier `intern`, `junior`, `senior`, `principal` | `orchestration:intern`, `orchestration:junior`, `orchestration:senior`, `orchestration:principal` |
| flatiron relay | `fi-relay`. The first prompt line is a tier, `best`, `cheapest` or explicit model ids. |
| `terminal` with `background=true` | `Bash` with `run_in_background: true` |
| `process_manage action=wait` | none: the harness restarts the turn on completion, so end the turn |
| `steer` | `SendMessage` |
| stop a child | `TaskStop` |

## Rules

- Start the manager with `claude --agent manager`. The dotfiles give that agent.
- Send all independent fan-outs in one message, with one `Agent` call for each unit. Separate messages run one after the other.
- Flatiron first. Dispatch `fi-relay` with the tier as the first prompt line. `fi-run.sh` walks the scored ladder of that tier from the `models.py` cache.
- A relay report `exit=75 unavailable` means: go up to the paid floor of the tier.
- A tier with no scored local model (super, or an empty ladder) uses its `orchestration:<tier>` agent. That agent runs on a paid model, so the report flags it.
- A failed check moves the unit up one tier. A child sends only strictly cheaper tiers or relays, to depth 3 (`CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH`).
- The scores and ladders are in `~/.cache/orchestration/models.json`. The SessionStart hook prints them. The policy (thresholds, paid ladder) is in `flatiron-routing.json`.

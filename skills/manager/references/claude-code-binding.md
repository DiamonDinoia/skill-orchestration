Load this file when the harness is Claude Code.

# Claude Code binding

The skills use Hermes tool names. Claude Code maps them as follows.

| Skill term | Claude Code |
|------------|-------------|
| `delegate_task` | `Agent` with `subagent_type` |
| tier `intern`, `junior`, `senior`, `principal` | `orchestration:intern`, `orchestration:junior`, `orchestration:senior`, `orchestration:principal` |
| flatiron relay | `fi-kimi-k3`, `fi-glm`, `fi-mistral`, `fi-kimi-k2-6` |
| `terminal` with `background=true` | `Bash` with `run_in_background: true` |
| `process_manage action=wait` | none: the harness re-invokes on completion, so end the turn |
| `steer` | `SendMessage` |
| stop a child | `TaskStop` |

## Rules

- Start the manager with `claude --agent manager`. The dotfiles provide that agent.
- Send every independent fan-out in one message with one `Agent` call per unit. Separate messages run in series.
- Flatiron first. The `claude_relays` map in `skills/tiered-subagent-dispatch/references/flatiron-routing.json` names the relay of each model. Dispatch the relay of the first rung of the tier ladder that has one.
- A tier with no relay rung uses its `orchestration:<tier>` agent. That agent runs on a paid model, so the report flags it.
- A failed check moves the unit one tier up. A child may dispatch only strictly cheaper tiers or relays, down to depth 3 (`CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH`).
- `fi-mistral` is pin-only. `fi-glm` and `fi-kimi-k2-6` are second opinions, not ladder rungs.
- The tier ladders are in the JSON file only. The SessionStart hook prints them filtered to the discovered models.

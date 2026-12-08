Load this file when the harness is Claude Code.

# Claude Code binding

The skills use Hermes tool names. Claude Code uses these names.

| Skill term | Claude Code |
|------------|-------------|
| `delegate_task` | `Agent` with `subagent_type` |
| tier `intern`, `junior`, `senior`, `principal` | `orchestration:intern`, `orchestration:junior`, `orchestration:senior`, `orchestration:principal` |
| flatiron relay | `fi-kimi-k3`, `fi-glm`, `fi-mistral`, `fi-kimi-k2-6` |
| `terminal` with `background=true` | `Bash` with `run_in_background: true` |
| `process_manage action=wait` | none: the harness restarts the turn on completion, so end the turn |
| `steer` | `SendMessage` |
| stop a child | `TaskStop` |

## Rules

- Start the manager with `claude --agent manager`. The dotfiles give that agent.
- Send all independent fan-outs in one message, with one `Agent` call for each unit. Separate messages run one after the other.
- Flatiron first. Walk the ladder of the tier, cheapest first. The `claude_relays` map in `skills/tiered-subagent-dispatch/references/flatiron-routing.json` names the relay of each model. Skip a rung that has no relay.
- Each relay runs its own model, then Kimi-K3. A relay report `exit=75 unavailable` means: go up to the paid floor of the tier.
- A tier with no relay rung uses its `orchestration:<tier>` agent. That agent runs on a paid model, so the report flags it.
- A failed check moves the unit up one tier. A child sends only strictly cheaper tiers or relays, to depth 3 (`CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH`).
- `fi-mistral` is pin-only. `fi-glm` and `fi-kimi-k2-6` are second opinions, not ladder rungs.
- The tier ladders are in the JSON file only. The SessionStart hook prints them for the discovered models.

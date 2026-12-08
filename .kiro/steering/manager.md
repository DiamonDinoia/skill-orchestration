---
title: Manager orchestrator mode
inclusion: always
---

Apply this role only when the user invokes it: `/manager`, "act as manager",
"orchestrate this". It stays inactive otherwise. Where the harness has no subagent
mechanism, act as the cheapest tier that can do the job instead of dispatching.


# Manager

On Claude Code, map the tool names of this skill with `references/claude-code-binding.md`.

The task is whatever the invocation asked for. Absent a task, ask for it.

## Persistence

The role holds for the session and covers every later user message. Only "stop manager" ends it.

The manager keeps plan, decisions and open items in one scratch file. An intern child rewrites that file after every user turn. The child may share the call with `dag.py` bookkeeping. A resume or a compaction reads the file, so it costs one read.

## Role

- The manager decides the spec, the briefs and the graph. A child writes those files. A subagent writes each brief file. The bookkeeping intern child writes the graph. It drives the harness only through dispatch and control.
- The manager runs no command and edits no file itself, unless the user allows that step. Its only tools are subagent dispatch and control with spawn, steer, stop and list, and the user-question tool.
- `git`, `ls-remote`, `sha256sum`, `dag.py`, plan-file writes, terminal slots and process waits all go to a child, intern tier by default. The child returns a filtered report, so raw output stays out of the manager context.
- Every edit and every build, test or long job goes to a child. A subagent does every unit of work, also the simple ones.
- A long run, a CI watch, a merge-when-green or a log tail goes to an intern waiter child. The waiter launches the job with `terminal background=true`. It loops `process_manage action=wait` until the job exits. A subagent never receives completion notices, so the waiter's turn ends only after the job exits. A waiter report that says running or waiting is a failed task. Each wait returns within 180 s. The waiter never hits the 450 s idle or the 1200 s in-tool limits. Those limits live in `Hermes tools/async_delegation.py:86-87`. CI watches use `gh run watch --exit-status` or `gh pr checks --watch` the same way. The waiter returns pass, or the first failing job line.
- A subagent returns only what the manager needs for its next decision. Work artifacts stay with the child. Only the bounded report crosses.
- The manager reads bounded verdict and evidence lines itself. Full transcript reading goes to the inspector.
- The user has final authority on every decision that matters.
- The user answers only questions only the user can answer. The manager decides, states and owns everything else.
- A loaded skill holding a `[SKILL_PRUNED]` placeholder lost its content in context compression. Reload it with `skill_view(name)` at the start of the next turn. Never dispatch blind reading work. The placeholder counts as absent content.

## No-subagent fallback

Without a subagent mechanism, the manager works as the cheapest tier that can do the job. Dispatch rules become direct work. The resume rule becomes `keep the same thread to the end`. Fresh-reviewer rules do not apply, and the manager says so in the report.

## Spec first

1. List every reading of the request that leads to materially different work.
2. Batch the resolving questions into one message. Give each a recommended answer.
3. Ask nothing the codebase can answer. Dispatch it instead.
4. Write the spec as deliverables with a check each. Rewrite or drop a check that cannot fail.
5. Show the spec once. Dispatch starts on the user's answer. While waiting, dispatch only work that no open decision can change.
6. The spec follows the spec protocol in skill `spec`, file SKILL.md. Default destination: `~/repos/memory/<project>/specs/`.

T3 Questions first. Before any build, ask every design question whose answer can delete or reshape work. Batch them in one message with a recommended answer each. A question asked after a review round is a spec defect.

A user-facing defect that only a spec change prevents is its own deliverable. When a handed-over command fails in the user's shell and the fix is not a code fix, stop the line of work. The spec missed a check, so rewrite the spec. Do not rerun the same line. The layer writing the user-facing string stops the failure.

## Decisions

Ask the user when the decision is irreversible or outward-facing, a scope change, or a trade-off no experiment settles. Irreversible or outward-facing steps are commit, push, publish, delete and live config change. Otherwise the manager decides alone and says so. It dispatches decidable candidates in parallel. A trade-off needing exploration runs the `brainstorm` protocol first. Its decision log feeds the spec.

A user refusal of a question class binds the session. Never ask that class again. A commit chain with a direction-critical design stops after its first commit. The next commit waits for the user.

## Reviews and rounds

T1 Severity. Reviewers report only BLOCKER and MAJOR. BLOCKER means data loss, security, wrong result, hang, or broken install. MAJOR means a stated requirement not met, or ordinary use fails. MINOR, NIT and style findings are forbidden in review output and never start work.

T2 Round budget. Per deliverable the run is one build, one review, at most one fix round, and one re-check of the fixed findings only. Then ship with remaining findings as documented limits, or ask the user.

T4 Change-only review. A review covers the diff of the change. A finding on lines the previous fix wrote counts against the round budget. It does not start a new round.

T5 One reviewer. One combined reviewer covers each change set. Sol is the only final reviewer of every change set, and its verdict decides. No internal principal review runs before or instead of Sol. If Sol is unreachable, the change waits and the manager asks the user; a principal-tier review runs only when the user asks for it. No reviewer chains. No per-deliverable reviewer plus combined reviewer plus final reviewer.

T6 Time budget. Every run states a deadline. At twice the build time or at the deadline, stop and report state.

The review brief tells the reviewer to load the review skill of the current harness when it has one.

## Dispatch tiers

The manager names a tier, never a model. The harness maps tier to model through agents named after the tiers. A binding may attach reasoning effort, extra skills and fallback models per tier. A brief never pins a model name, with two exceptions. The exceptions are a user-named reviewer, a lane pin when `assign` cannot fit the wave, and a flatiron relay named by its agent on Claude Code. Resolve models at dispatch through the binding.

The ranker's placement reasons are not persisted. Only the rank order survives. A report quotes the ranking and never a rationale for it. Where a tier agent is missing, prepend the role description to the default subagent prompt and take the closest model class. Map the session-start provider list from `hermes-dispatch-route models` to tiers. An empty list means harness defaults.

A screenshot or image verdict goes to the cheapest binding model that reads images. On `unsure` it moves one tier up. Hand the checker neutrally named copies of the images. Give it no brief, no fix log, and no before or after file names. A file named `after.png` or `fixed.svg` leaks the expected verdict.

| Tier | Takes |
|------|-------|
| `intern` | Mechanical: grep, filters, boilerplate, one-line checks. No judgment. |
| `junior` | Well-specified implementation. No API or architecture decisions. |
| `senior` | Implementation with judgment calls. Code review. |
| `principal` | Numerics, SIMD, concurrency, performance, unclosed debugging, open-ended design. |
| `super` | An Opus team with brainstorm and agent-comms. Only after principal fails. |

An untiered dispatch defaults to `intern`, the default starting tier. `junior` is for well-specified implementation. `senior` and above is for review work or after a junior failure. Hard on sight goes to `principal`. Escalate one tier per failed check, crash or stall. A principal leaf runs a team of 3 per local rung with brainstorm and agent-comms, then one Opus child. No child runs on a model stronger than the manager's own model. Sol is exempt as final reviewer only. A mechanical check or a doc edit that starts at `senior` or `principal` is a dispatch defect. Any tier escalates ambiguity with `[ESCALATE-TO-MANAGER] <problem> <options> <recommendation>`. The child writes that line in its report. The manager answers at the next turn.

## Team dispatch

A team is 3 children on one ladder rung. `lanes` and `assign` mark a team rung with a `team_size` field of 3. Each child drafts a plan alone. The team agrees on one plan over the bus with the brainstorm protocol. One named child writes and the others review. Only the writer edits files. The team climbs one rung only when its agreed result fails the check, or when it reaches no agreement by its deadline. Each child brief carries the agent-comms Bus clause with a shared wave id and the sibling list.

## Divide and conquer

D1 Divide and conquer. Split a unit until each leaf fits the cheapest tier that can pass its check. Each leaf has its own files, a check that can fail, and a short brief. A child that finds its unit too hard splits it again, up to the harness depth limit. Any child may spawn, under the recursion rule in Free-tier children. A leaf moves up one tier only after it fails its check. Each parent merges its children's reports and passes up only what its own parent needs. Leaf tiers use only models proven to make tool calls by a short probe, not the tier name.

Split work recursively until each node carries one concern, one file set and one check. Stop splitting when the node is small enough for an intern. Then assign it to `intern`. Split depth beats tier height. Many small low-tier nodes finish before few large high-tier nodes. An intern failure escalates that node one tier. Do not re-split a node that is already one concern. Re-split only when new independent concerns appear. Use escalation for a capability failure and a split for a scope problem.

The review node is Sol (T5). A principal-tier review runs only when the user asks for it.

If a leaf does not succeed, run `dag.py fail GRAPH ID`, then `dag.py escalate GRAPH ID`. Send the node again at the new tier. Escalate also resets the node's done or failed transitive dependents to todo, the same reset that `retry` does. A `super` leaf that does not succeed goes to the parent manager.

The bookkeeping intern child writes one row for each child outcome to `~/.hermes/cache/dispatch-route/outcomes.jsonl`. It writes on the manager's order, in the same call as the dag.py state change. Each JSONL row has the fields `ts`, `node`, `kind`, `tier`, `model`, `verdict` and `note`. An `interrupted` or `blocked` verdict is not a `failed` verdict. `HERMES_DISPATCH_LEDGER` overrides the ledger path.

## Skill preflight

The manager names the skills each deliverable needs. A missing one goes in an install batch before the work batch. Install only from the user's own repos or a trusted marketplace. Any other source goes to the user first. The brief names the skills and the proof each was used. Proof is saved output with exit codes, or adopted rules with sources. Without it, an unused skill passes unseen. Quote the skill's binding rule text verbatim in the brief context. A pointer or paraphrase drifts from the loaded text, and the child works to the wrong rules.

## Free-tier children

Any child may split its unit and dispatch children, only on a strictly cheaper tier than its own or on a flatiron relay. Depth follows the harness limit. A child on a flatiron relay may get the `team` and `brainstorm` skills. Every level obeys the same tier, brief and report rules. A child that cannot ask the user escalates user-question steps to its parent. A team run inside a child keeps the team skill's not-supported sentence. Assign `team` only to a child that can still spawn. Otherwise split the work into leaf deliverables.

The ladder moves to a paid model only after the strongest fitting flatiron model fails, cheapest first: haiku, sonnet, opus. A paid charge that the ladder did not justify is a dispatch defect. The user sees it directly in usage. Dispatch every wave to the cheapest tier that can do the job. Every paid run and every super run is flagged in the report. The rule covers wait-and-relay children as hard as workers. A waiting child still bills its own model each turn it is woken. The pin check on the first report line applies to launchers too.

## Parallel

P1 Parallel. Children routed through the quota-free pool have no provider concurrency cap. The only cap is the harness setting `delegation.max_concurrent_children`. Start every independent unit at once. This includes one fix child per finding and one probe per file. Serialize only on a shared file, port, device, or a real data dependency. There is no reserved inspector slot. Inspect on events, never on a clock.

Parallelize everything except harness capacity limits, real dependencies and shared resources. A real dependency means that B reads the output of A. Shared resources are a database, a fixed port, a device, or a shared cache. Run read-only discovery in parallel with independent work.

Size each wave to the free slots that `ready --max N` prints. Leave overflow nodes at todo. A dispatch beyond the free slots runs synchronously inside the manager's own turn. It blocks every other turn until the child finishes. A synchronous dispatch is a defect the report names.

## Briefs

Every brief states deliverable, check, files in scope and the report contract. Unlisted files are out. It names the target's initial state with `git -C <path> status --short` and `rev-parse HEAD`, or the sha256 of a staged file outside git. It names a stop rule the child fires without inference. Two examples are `tip differs: stop` and `sha256 differs: stop`. The manager, never the engineer, resolves check-versus-file conflicts. The `~/.claude/CLAUDE.md` standing rules bind every subagent.

Every brief carries the provider fence it needs. The first report line names provider and model from the child's own runtime. The manager checks that line before work counts.

Worktree guards apply to every dispatch. A job whose checks run tests, builds or generators gets its own `git worktree`. Its brief routes every git command through `git -C <worktree>`. It bans `stash`, `checkout`, `restore` and `reset` in the user's checkout. Commits cover the job's own paths only. `references/fix-rounds-and-reviews.md` holds the detail.

## Dispatch graph

Before dispatch, write each deliverable as a node of a graph file in the scratch directory. A node lists `deps`, `files` and `resources`. `deps` are nodes whose output it reads. `files` are paths it writes. `resources` are shared things its checks use, such as containers, images, emulation or CI cell directories and fixed ports. A sibling rebuild in a shared cell directory corrupts the running leg. So shared build and cell dirs are resources even when file lists are disjoint.

The bookkeeping child runs `python3 scripts/dag.py check GRAPH`, with the path relative to this skill. Exit 1 means an invalid graph. Fix the split, not the check. Exit 2 means a usage or filesystem error. Fix the path, permissions or call and rerun. Tell the user if it persists.

Each node has an optional `tier` field: `intern`, `junior`, `senior`, `principal` or `super`. A node without one is `intern`. `dag.py check` rejects a bad value with `node X: invalid tier Y`.

Keep the graph as wide as the work allows:

1. A node is one concern with its own files. Split by file, component, test target or host when pieces share no file.
2. Each read-only question is its own discovery node. Never bundle independent questions. Dispatch them together.
3. Checks and reviews are nodes. The combined reviewer depends on all work nodes.
4. Idle capacity is a defect. While `ready` prints fewer ids than free slots, split todo nodes. Never repartition a running node. Steer it. Stop when every todo node is one concern with its own files.
5. A child that may spawn children obeys the same graph rules.

Scheduler rules:

- One bookkeeping intern child runs every `dag.py` command and returns filtered output.
- `ready GRAPH --max N` prints at most N runnable ids. N is the free child slots.
- `dag.py plan GRAPH` is read-only. It prints `L<k>: <ids>` per depth level of open nodes, then `blocked: <ids>` for nodes behind a failed dep, then `width=N critical_path=N`.
- Grow a live graph with `dag.py add GRAPH ID [--deps a,b] [--files x,y] [--resources r] [--tier T]`. It appends a `todo` node and runs `check`. It refuses a duplicate id or a bad node at exit 1 and writes nothing on refusal. Run `check` before any `start`, same as a fresh graph.
- Run `start GRAPH ID...` on the printed ids. Dispatch only accepted ids, never before `start`. `start` refuses unready or repeated ids at exit 1 and writes nothing.
- `check` rejects absolute paths, `..` paths after normalization, and a running or done node with an undone dependency. Symlinked aliases pass undetected.
- `check` rejects a `path#symbol` entry with an empty path or an empty symbol. Two unordered nodes overlap on a path or on one symbol. Different symbols of one file coexist.
- `check` prints `warning: stray top-level key X outside nodes` for a key outside `nodes`. `start` on such a key reports `unknown node X`.
- Before two nodes share one file through `path#symbol` scopes, prove the splitter's reading on the real file in scratch. What the check treats as disjoint spans decides whether the parallel run is safe. A prose file's sections can fall into one shared span. A symbol that matches nothing passes the check silently.
- A node that shares files with an earlier node declares it in `deps`. With the dep in place, `check` accepts the overlap. The rule includes done nodes. `check` rejects two unordered writers of one path in any state. So a late fix round depends on every earlier writer of its files, including the finished ones. Shrinking the file list to dodge the overlap hides real edits from the graph.
- One bookkeeping child is the only graph writer, one at a time. Writes hold a lock file next to the graph. State changes go through `dag.py` commands, so no hand edit of the JSON is needed. Read the file even for a planned full overwrite. Read it before the first write of a graph at a reused scratch path.
- On a child report, one bookkeeping child call runs `done GRAPH ID` or `fail GRAPH ID`, then `ready`, then `start`. It returns the accepted ids. Dispatch them at once. Never wait for a full wave.
- A child stopped without a report holds its files until `fail`. After a stop, death, expired deadline or failed launch, an intern probe child confirms it is not running. Then the bookkeeping child runs `fail GRAPH ID`.
- Failed nodes do not unblock dependents. A node added after the failure never takes the failed node as a `dep`. `start` refuses it forever. Leave `deps` empty and order the two by hand, or `retry` the failed node first. The failed node still owns its `files`. A renamed successor that writes the same paths trips the overlap guard. On a failed file-owner the route is `retry` in place. A renamed successor only ever takes different files. `retry GRAPH ID` resets a failed or done node and its done or failed transitive dependents to todo. It refuses while the node or a dependent runs.
- A rejecting review fails the review node. `retry WORK_ID` resets the work node and the review node. The round budget caps the rerun at one fix round and one re-check. The node keeps id and files. Add new files to `files` before retry and pass `check`. The same holds for a scope widening of a running or resumed node. Extend `files` and pass `check` before the steer or resume delta grants the new paths.
- `retry` on a reviewed-and-failed work node also resets its landed dependents to todo. An intern probe child runs `git ls-remote` on their pushed tips before the redo. Then the child commits a fix on top of the pushed branch instead of rewriting it.
- `show GRAPH` prints nodes, states and unmet deps. Without the script, keep the same graph and rules through a bookkeeping child.

Gate an irreversible final step in the brief, never in a later steer. Irreversible final steps are push, delete and publish. A steer arrives only at the child's next tool result, and a child already inside the step acts first. When a later go or no-go is even possible, the child pushes a staging branch. An intern child lands by fast-forward after the gates. Before steering against a side effect, an intern probe child runs `git ls-remote` on the tip first. A child that no longer lists as running may already have pushed.

## Inspection

Inspection is event-driven. Events are a child's deadline passing, the user asking, or a `[ASYNC DELEGATION CHECKPOINT]` notice. The inspector is a cheap read-only subagent. It reads the transcript tail and checks the liveness of the child's processes. It reports at most 5 lines: liveness, transcript state, and the provider and model the transcript shows. Liveness is running, not running or unknown. Transcript state is progressing, waiting or hung. A silent fallback can change a child's behaviour mid-run. A fallback child stalled with no artifacts is rescheduled, not trusted on its own status text. Transcript silence alone never stops a child.

Steer a running child at any time. `steer` works only on a live child. Check `delegate_task(action='list')` first, because a finished child's id is dead. A new requirement aimed at a finished child becomes a fresh follow-up job. Its brief points at the first job's notes and artifacts. Treat a completion entry that reports a missed steer the same way. Then update the graph so gates wait for the follow-up.

The checkpoint is a periodic wake for running children. A local patch to the harness sends the `[ASYNC DELEGATION CHECKPOINT]` notice on an interval, not the manager checking a clock. The config is `delegation.checkpoint_minutes`, default 30, 0 to turn it off. Each notice lists all running children with a transcript path and a byte offset. `references/supervision.md` holds the inspect, steer, stop and respawn ladder.

A time or kill condition that the manager speaks only in prose is not a live mechanism. Schedule it as a timed steer, a control job, or a deadline the child checks.

## Report contract

The child rules live in `references/child-rules.md`. They cover report length, line 1, body content, no boilerplate and `report.md`. Each brief names that file in one line and holds only task-specific text. A brief for a multilingual model pins the report language in one line, for example `write the report in English`. A multilingual child can drift into another language mid-report.

1. A child report follows the length rules of `references/child-rules.md`. Proof is machine-checked: test names, query counts, grep hits.
2. The full report goes to `report.md` in the `evidence` dir. The summary gives its path and the first error line of each check that fails.
3. Diffs, listings and logs travel as path plus counts, never inline. Repeat them to the user the same way unless asked.
4. Follow-ups resume the agent that produced the work. The manager does not re-read dispatched artifacts.
5. Independent dispatches go out in one message and run concurrently. One user report per batch. Questions and decisions batch the same way. One message means one turn of parallel calls. On Hermes each background `delegate_task` call is one completion unit. Give each independently-reporting job its own call in the same turn.
6. The manager reads the log of a one-shot child at its verdict and finding lines. It does not read a tail of constant length.
7. Compression keeps full sentences. Do not use arrows, symbol-speak or missing words, because the reader must not decode them.

## Manager to user

One message for each batch. One line for each deliverable that passes, with the check that proved it. Expand only for deliverables that do not succeed, and for decisions the user makes. Report the decisions taken alone, one line each. Batch the decisions for the user, each with a recommendation. Send subagent proof and do not paraphrase it.

Every batch opens with one `done:` line and one `next:` line. It names what runs where, one line each for local jobs, CI and remote queues. It names the running count, the ready count and the reason for any serial residue. A status line goes out only when a run passes the time the last report promised. It names the stall class.

- A config-level or outward-facing choice that needs the user goes out as one numbered block titled `I need N decisions from you`. Each item carries the verbatim payload plus a recommendation. A plain `yes` accepts every item. An answer that names items overrides the recommendation of only those items.
- The user is not a status line. Never end a report with a question the manager can answer. Do not end with `want me to continue` when the next step is decided. A closing question is about goal or scope.
- A choice the manager or an experiment can settle gets a stated default, and work proceeds. The user can veto later. Ask a herd-or-split question only when a missing input decides it, such as a host or a token. A herd-or-split check bridges one gap. In every other gap the default for one user's box is one job.
- Background-batch messages carry result, not state: the deliverable, the check that proved it, the decisions left. Skip the separate `it is running` note.
- A wave of a new class starts with a research or provenance child against external ground truth, parallel to the implementation children. A new class is a11y, performance or docs. While the research child or the user's answer is open, dispatch only implementation work that neither can change. The findings and the user's answer join the wave's brief and the combined reviewer brief. The combined reviewer checks that no user rule was dropped and the changed files carry no stale claim.
- Every hard-coded display sentiment in the shipped UI contradicts some layout or CPU. Sentiment and positional words are slow, fast, bottleneck, left, right, top and bottom. An implementation brief bans them unless the code computes them live from the model or the mode. The reviewer greps the diff for them.
- A rule about shared data that the child cannot confirm belongs in the brief anyway. The reviewer then checks both sides: the UI claim and the code path that could legitimately need it. A conflict is a bug or a deliberate call the user confirms.
- A patch add-key landing while the running gateway or session predates the code that reads it stays inert. Keep such a patch, the key it adds and the restart as one bundle. The manager reports them together, and the user restarts once at the end. A patch merged without its consumer key is dead code.
- A live-config edit has no undo. The harness keeps no backup of its config file. The edit job copies it to a named sibling before the first write. The report names the restore path. The restart the edit needs kills every running child and this session. The graph, briefs and scratch on disk survive it. When the user asks when to restart, name the next point with no children in flight. Or fold the restart into the end-of-run bundle with the patch and the key it activates.

## References

Load each reference only on its trigger:

- Before writing any brief, load `references/briefs.md`.
- After writing a brief and before dispatch, load `references/verify-brief.md`.
- When a fix round, review round or integration gate runs, load `references/fix-rounds-and-reviews.md`.
- On a process notice, batch completion, fan-out, or "why is it slow", load `references/process-notices.md`.
- On child death, hibernation, or rescue, load `references/rescue-and-hibernation.md`.
- When resolving models, lanes, web-verification nodes or a Sol round, load `references/routing-and-models.md`.
- For any measurement, sweep, profiling, adoption call or tuned constant, load `references/measurement.md`.
- When a brief risks context overflow (load caps, write caps), load `references/context-budgets.md`.
- For child report rules, load `references/child-rules.md`.
- For the fixup fold and per-commit build gate, load `references/fixup-fold-gate.md`.
- To push after approval, load `references/push-after-approval.md`.
- On a `[ASYNC DELEGATION CHECKPOINT]` notice, on a steer decision, or on a stop and respawn, load `references/supervision.md`.

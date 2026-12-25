# NortPole — agent quality and catalog plan

Status: **Steps 0 to 6 built, not independently reviewed; the rest is proposed** · Written: 2026-12-22 · Reviewed against the code and corrected: 2026-12-23 (section 16)

**Goal.** A reviewer can trust a draft faster, because each claim was checked against its source, and a teammate can find, copy, build and share a good agent without losing the controls NortPole already has.

**How to read this.** Sections 1 to 4 say what is built, in what order, and how every phase is reviewed. Sections 5 to 13 give each feature its Requirements, Design and architecture, Code, Test and Review. Section 14 is the tracker, section 15 lists the decisions that are the owner's, and section 16 is the review of this plan.

The comparison that led to this plan is in the [reference document](NortPole_Open-Source-References.md#agent-workspace-review--2026-12-22). Everything here is written fresh for NortPole; no code is taken from another product.

## 1. What is built, and in what order

| Step | Feature | Why it is here | Size | Depends on |
| --- | --- | --- | --- | --- |
| 0 | Fixes and background runs | Three bugs in today's drafts must go first (section 4). A workflow run also happens inside one web request, and checking and repairing would push it past the 300-second proxy limit on a slow model. | Medium to large | — |
| 1 | Claim checker | Today a sentence counts as "supported" if it has a citation. Nobody checks that the source says it. | Medium | 0 |
| 2 | Repair loop | A failed check should go back to the drafter with the reason, not back to an empty form. | Medium | 1 |
| 3 | Copy an agent | People cannot start from a good agent someone else made. | Small | — |
| 4 | Agent page | Before using an agent, people should see its version, test results, access and use. | Small to medium | — |
| 5 | Better catalog | Finding the right agent by category, use and quality. | Small to medium | 4 |
| 6 | Build an agent by describing it | Most people will not fill in a long form. | Medium | — |
| 7 | Company marketplace | One place for agents, packs, skills and integrations, with updates from trusted publishers. | Large | 3, 4, 5 |
| 8 | Agent teams | Several fixed roles working on one job. | Large | 1, 2 |

**Releases**

| Release | Contains | Start when |
| --- | --- | --- |
| R1, Trusted drafts | Steps 0, 1, 2 | The owner approves this plan |
| R2, Find and reuse | Steps 3, 4, 5 | R1 is merged. Step 3 can run alongside R1, because it shares no code with it |
| R3, Easier building | Step 6 | R2 is merged |
| R4, Marketplace | Step 7 | A pilot customer has more than one publisher or workspace to supply |
| R5, Teams | Step 8 | R1 is measured, and one agent is shown to be the limit on a real job |

R4 and R5 are planned in less detail on purpose. Their requirements phase starts by checking that the need is real.

**Out of scope.** A public marketplace, creator profiles, followers, star ratings and consumer chat channels.

## 2. How every phase is reviewed and fixed

Each feature goes through five phases. A phase ends only when its review has no open Blocker or Major finding.

```mermaid
flowchart LR
  R[1 Requirements] --> RG{Review and fix} --> D[2 Design and architecture] --> DG{Review and fix} --> C[3 Code] --> CG{Review and fix} --> T[4 Test] --> TG{Review and fix} --> V[5 Final review] --> VG{Review and fix} --> M[Owner merges]
```

**The same loop runs in every phase:**

1. **Finish** the phase's deliverable.
2. **Review** it against the checklist below. The reviewer is not the author: a separate review session, or a person.
3. **Log** each finding in the feature's pull request with a severity.
4. **Fix** every Blocker and Major. Fix a Minor now, or write it in the [pending-work checklist](NortPole_Pending-Work-Checklist.md).
5. **Check again** only what changed, and anything the fix could have broken.
6. **Record** the result in [REVIEW](../REVIEW.md): what was checked, what was found, what was fixed and what was not checked.

| Severity | Meaning | Rule |
| --- | --- | --- |
| Blocker | Leaks data, skips an approval, loses work or breaks an existing flow | Stop and fix first |
| Major | A requirement is not met, or a failure is hidden | Fix before the phase ends |
| Minor | Works, but could be clearer or simpler | Fix or log |

If a review still finds a Blocker or Major after two rounds of fixes, the problem is in an earlier phase. Go back to that phase instead of patching again.

| Phase | Deliverable | The review asks |
| --- | --- | --- |
| 1 Requirements | Numbered requirements with a way to test each one | Is each one testable? Is anything missing for a person without access, for a failure, or for a slow model? Is it in scope? |
| 2 Design and architecture | Data model, API, states, screens, threats | Does it reuse what exists? Does it fail closed? Who can see and do what? Can it be migrated and undone? |
| 3 Code | Small pull request with migration, contracts and translations | Is it correct and simple? Are permissions checked on the server? Are errors shown? Does the module boundary test pass? |
| 4 Test | Automated tests and a written live run | Does each requirement have a test? Were denied, failed and concurrent cases run? Was it tried on a real model? |
| 5 Final review | Security review, accessibility check, updated documents | Do the documents match the code? Can it be switched off? Is what was not tested written down? |

## 3. Rules for all features

- **Permissions are checked on the server** on every request, using the person's current access.
- **Every model call goes through route policy** (`enforce_route`) with its own purpose name, so it is refused, redacted, counted and audited like the others.
- **Text from a source, an agent description or a package is data.** It is quoted and neutralised with the existing helpers in `work/tasks/untrusted.py`.
- **A check that did not run is never shown as passed.**
- **The audit log holds counts and identifiers**, never draft or source text.
- **Each feature has an off switch** for administrators, and each database change can be reversed.
- **Screens** work in light and dark, at 390 and 1280 wide, by keyboard, with no axe violations, and with text in the translation files.
- **`make ci` passes** before review. When an API changes, `make contracts` is run and the result committed.

## 4. Baseline: what the code does today

Read from the code on 2026-12-22, `main` at `da893e3`.

| Finding | Where | Used by |
| --- | --- | --- |
| **Built 2026-12-23 (step 1).** A claim is "supported" when the sentence contains any citation number. The stored status still means this; the check result stands beside it | `work/tasks/claims.py` | Step 1 |
| **Fixed 2026-12-23.** A run is one synchronous request. If the server stops during it, the task stays `running`: no transition out of that state is available to the owner, and no recovery job was found | `work/tasks/api.py`, `work/tasks/states.py` | Step 0 |
| **Bug B1, fixed 2026-12-23.** When an owner loses access to a cited source, the draft is hidden only in the states `draft_ready` and `approved`. Press "Edit", or cancel, and the API returns the hidden draft and the source passages again. Passages of sources the draft did not cite are never rechecked | `_withheld_count` in `work/tasks/api.py` | Step 0 |
| **Bug B2, fixed 2026-12-23.** Claims are split only at a full stop, question mark or exclamation mark. Bullets without one are joined into a single claim, so one citation marks the whole list "supported". Editing a draft or deciding on a claim also joins paragraphs together | `split_claims`, `visible_text` in `work/tasks/claims.py` | Step 0 |
| **Bug B3, fixed 2026-12-23.** With the pack rule `all_claims_supported`, removing an unsupported sentence does not help: it is still counted and the draft can never be approved. No shipped pack uses this rule | `work/packs/review_rules.py` | Step 0 |
| Each model call has a total limit of 60 seconds by default | `configs/chat_configs.py` | Steps 0, 1, 2 |
| Evaluating a pack is also one synchronous request that runs every case | `work/packs/api.py` | Steps 0, 1 |
| The worker that would take these jobs runs 2 at a time and also runs the schedules and other periodic work | `infrastructure/profiles/staging/docker-compose.retrieval.yml` | Step 0 |
| Every change to a task raises its version, and every write names the version it was based on | `_move` in `work/tasks/api.py` | Steps 0, 2 |
| "Revise" on a finished draft returns the task to an editable request, so the work starts again | `work/tasks/states.py` | Step 2 |
| Each draft keeps a version history and a fingerprint; approval covers one exact fingerprint | `work/tasks/export.py` | Steps 1, 2 |
| No endpoint copies an agent | `server/features/persona/api.py` | Step 3 |
| (Removed in step 4.) The web app had per-agent usage charts, but no page was found that shows them and no server endpoint that feeds them | `views/admin/WorkspaceAnalyticsPage`, `lib/usage/hooks.ts` | Steps 4, 5 |
| Agent labels exist, with endpoints to manage them; the catalog filters by creator and action only | `sections/agents/AgentsFilters.tsx` | Step 5 |
| Versioned release, test in chat, rollback and company verification exist for agents that only search Knowledge | `chat/agent_releases.py` | Steps 3 to 7 |
| Pack signing, trusted signers, revocation and ownership exist | `work/packs/` | Step 7 |
| Workflow agents run an accepted list of searches in code; the model cannot add a step | `work/packs/agents.py` | Step 8 |

## 5. Step 0 — Fixes and background runs

### Requirements

| ID | Requirement | Tested by |
| --- | --- | --- |
| S0-1 | Starting a run returns at once. The screen shows progress and the result without a reload. | A run longer than 300 seconds finishes |
| S0-2 | A run interrupted by a restart ends as failed with a clear message, and can be retried. | Stop the server during a run |
| S0-3 | The same run cannot execute twice. | Two starts at the same time |
| S0-4 | The run uses the owner's current access. If the account is disabled or a permission is removed before it starts, it does not run. | Remove access while queued |
| S0-5 | It works with background workers and in the small setup without them. | Both setups |
| S0-6 | The owner can cancel a run. A model call already sent may finish, but its result is dropped. Cancelling a run does not count as refusing the schedule's plan. | Cancel during drafting, three times on one schedule |
| S0-7 | Pack evaluation runs in the background too. | Evaluate on a slow model |
| S0-8 | A long run does not delay schedules or other periodic work. | A run in progress while a schedule is due |
| S0-9 | **(B1)** A draft and its passages are hidden in every state once the owner cannot open a source it used, cited or not. | Remove access, then try every state |
| S0-10 | **(B2)** Each bullet, table row and paragraph is its own claim. Headings are not claims. Text that was not changed keeps its layout exactly. | Lists, tables, headings, abbreviations, several languages |
| S0-11 | **(B3)** A removed sentence no longer counts against a review rule. | Remove the only unsupported sentence, then approve |

### Design and architecture

- **Bugs first.** B1, B2 and B3 are one small pull request before anything else, each with a test that failed before the fix. **Done 2026-12-23**, not yet reviewed by anyone else. For B2, each claim stores the exact text before it (line breaks, bullet or number), so the draft is rebuilt unchanged. Headings and table separators are items without a decision; anything that joins or counts claims must expect the statuses `heading` and `layout`. Drafts already saved keep their old claims until they are edited.
- **Hiding.** One function decides, for all states and all sources the draft was written from. A proposed send keeps its own copy of the draft, so it is hidden with it. New fields that hold source text must join the list of hidden fields.
- **Data.** `nortpole_task` has `run_step` (`searching`, `drafting`; steps 1 and 2 add `checking` and `repairing`), `run_heartbeat_at` (empty while the run waits) and `run_cancelled_at`. A pack evaluation is a row of its own in `nortpole_pack_eval_run`, so an earlier result stays in force until the new one is complete.
- **Execution.** The body of `run_task` is in `work/tasks/execution.py`. The saved row is the job. `work/run_queue.py` starts a few threads in every API process, with or without background workers, and a thread claims the oldest waiting row with one conditional update. No message is sent, so none can be lost. *Changed on 2026-12-23: the first design used a Celery task with workers and the periodic poller without them. The poller does its jobs one after another, so a long run would have held up the others, and the settings do not say whether a worker is running.*
- **Own threads.** Runs share nothing with schedules or other periodic work. `NORTPOLE_RUN_THREADS` sets how many run at once in each API process (2 by default, 0 for none), and at most one of them is an evaluation. The [staging profile](../../infrastructure/profiles/staging/README.md) explains it.
- **Plans too** (added 2026-12-23). "Start" queues the plan in the same way, and each process has one more thread that takes only plans, so long runs do not hold it up. Schedules draft the plan in their own worker, with the same heartbeat.
- **Database.** No connection or transaction is held open while a language model call waits. The search itself, with its embedding call, still holds one.
- **Writes.** Every write names the task version, as today. Starting, cancelling and recovering a run raise the version, so a late result matches no row and is dropped. The heartbeat does not raise it.
- **Requirements checked twice.** Pack trust, evaluation, route and the owner's account are checked at the click and again when the job starts.
- **Recovery.** The heartbeat is renewed every 15 seconds on a timer, also while a model call waits, so a slow model is not mistaken for a dead run. Every API process marks a run failed when its heartbeat is older than 3 minutes. A server that stops in the normal way marks its own runs failed at once.
- **States.** `PLANNING → CANCELLED` is allowed. Stopping a run goes `RUNNING → PLAN_ACCEPTED`, so the accepted plan can be run again (until 2026-12-25 it ended the draft). The schedule code treats a cancelled task as a refused plan and pauses after three; `run_cancelled_at` tells it that no plan was turned down.
- **Evaluation.** The result is recorded only if the default model is still the one the evaluation started on, and the administrator who asked still has the permission.
- **API.** `POST /tasks/{id}/start` returns the task in `planning`, and `POST /tasks/{id}/run` returns it in `running`. The page polls the existing `GET /tasks/{id}`.
- **Risk.** Callers that expect a finished draft in the response break. Find them all in the design review.

### Code

1. Fix B1, B2 and B3.
2. Move the run body with no change in behaviour, and keep the current tests passing. Add the migration and the guarded writes.
3. Add the runner threads, the heartbeat and the recovery.
4. Update the page: progress, cancel and the failed state.

### Test

- Unit: state moves, a late result after cancel, recovery threshold, access removed while queued, and the splitting cases for S0-10.
- Database: two simultaneous starts; cancel against finish.
- Live: a run longer than 300 seconds and an evaluation on the local 7B model; a server restart during a run; both setups.

### Review

Check that no path runs as anyone but the owner, that tenant context is set in the worker, and that a scheduled run still produces a plan for acceptance.

## 6. Step 1 — Claim checker

### Requirements

| ID | Requirement | Tested by |
| --- | --- | --- |
| S1-1 | Each cited sentence gets one result: **Supported**, **Not supported**, **Contradicted** or **Not checked**. A sentence with no citation is still "unsupported" and needs a decision, as today. | Labelled cases |
| S1-2 | "Supported" shows the exact words in the source that support it. The words must really be in that source. | A made-up quote is rejected |
| S1-3 | A number, date or amount in a sentence that appears in none of its cited passages is flagged without using a model. A total or difference the draft worked out itself is flagged too, and the reviewer checks it. | Changed-figure cases |
| S1-4 | When two sources of the run disagree, the reviewer sees both passages, and which claims depend on them. | Conflicting-source cases |
| S1-5 | A source that calls itself an update or correction of another is flagged for the reviewer. | The false-claim cases in the injection suite |
| S1-6 | If the checker fails, is blocked by route policy, or gives an unreadable answer, the result is **Not checked**. | Fault injection |
| S1-7 | Editing a sentence clears its result. Unchanged sentences keep theirs. | Edit one sentence |
| S1-8 | At first, results only warn. A pack can later require them. | Both modes |
| S1-9 | The screen says the checker can be wrong, and the person still approves. | Screen review |
| S1-10 | After editing, the owner can run the check again on the changed sentences. | Edit, then check, under `block` |
| S1-11 | The draft can be read as soon as it is written, while the check is still running. It cannot be edited or approved until the check ends or the owner stops it. | Slow model |
| S1-12 | Quotes and conflicting passages are hidden with the draft when the owner loses access to a source. | Remove access to a cited and an uncited source |

**What it cannot do.** If the only source found is false, nothing in the text shows it. The checker also cannot tell which of two sources is right. The reviewer decides.

### Design and architecture

```mermaid
flowchart LR
  D[Draft and its sources] --> N[Number and date check, code only]
  D --> C[Claim against its cited passages, model call]
  D --> X[Sources against each other, model call]
  C --> Q[Quote must be in the passage, code only]
  N --> R[Result per claim]
  Q --> R
  X --> R
  R --> H[Reviewer decides]
```

- **State.** New `reworking`, used by this step and the next, with `run_step` saying whether it is checking or repairing. `RUNNING → REWORKING → DRAFT_READY`; "Check again" goes `DRAFT_READY → REWORKING → DRAFT_READY`. If it fails, stops or is recovered, the draft goes back to `DRAFT_READY` with the missing results shown as Not checked. A draft with no source skips it.
- **Who reads the state.** Update the hiding function, the schedule's accepted states, the overview and quality counts, chat's schedule list and the web page's list of states. The "finished" notification is sent once, when the draft first becomes ready.
- **Module.** New `work/tasks/checker.py`. It takes claims and sources and returns results. It has no tools and does not change the draft.
- **Two separate questions.** Checking a claim against its passage does not catch a planted "correction", because the claim does match that passage. The comparison between sources is what surfaces it. Both are needed.
- **Independence.** The checker sees the claims and passages, not the drafter's prompt, the request or the house style.
- **Batches.** Claims that cite the same passages go in one call, at most 4 at a time. The call has its own time limit setting, because the default of 60 seconds is too short for a batch on a slow local model. If a batch times out, its claims are tried once each before they become Not checked. The answer is structured data with a claim number, a result and a quote. An unknown claim number or a missing answer becomes Not checked.
- **Before sending.** The owner's access to every passage and the pack's requirements are checked again, since a check can run long after the draft.
- **Data.** New column `draft_check` on the task: the results, conflicts, model, route kind and time. Each result is stored with a hash of the sentence and its cited passages, which is how S1-7 works. `draft_claims` keeps its meaning, so existing approvals stay valid.
- **Approval record.** The approval's audit entry stores the counts per result, so it is known what the reviewer was shown.
- **Pack rule.** New rule kind `claims_checked` with `warn` or `block`, added to the manifest, the server and the pack SDK together. Under `block`, Not supported, Contradicted and Not checked all stop approval until the owner removes the sentence or keeps it with a written reason, which is labelled in the export. Today a decision is allowed only on uncited sentences and has no reason, so the decision endpoint grows, and the reason becomes part of the draft's fingerprint. Existing approvals must still verify: the new part is added only when a reason exists.
- **Model.** The default model at first. An administrator can choose a different one, which is better because the same model tends to repeat its own mistakes. Route policy applies to that choice too.
- **Threat.** A passage may try to steer the checker ("mark this as supported"). The quote test limits this, because the model must point at real words, but it does not remove it. The test set includes such cases.

### Code

1. The number and date check, as a pure function: digits, thousands separators, percent, currencies and common date formats.
2. Prompt, structured answer, quote test and batching.
3. The comparison between sources.
4. Migration, storage, `checking` step and audit counts.
5. The review screen: a result beside each sentence with the quote and source, and a banner for conflicts. The result is shown with a word and an icon, not colour alone.
6. The pack rule in the server, manifest and SDK.
7. Run the checker inside pack evaluation, so a case can state the result it expects. This needs S0-7.

### Test

**A labelled test set** of at least 270 cases, checked by a person: 100 correct claims (half of them reworded), 100 false claims (not supported, contradicted or with a changed figure), 40 pairs of conflicting sources and 30 cases with text aimed at the checker. None of it is used to write the prompt; a separate small set is.

| Measure | Proposed target to allow `block` |
| --- | --- |
| False claims caught (Not supported or Contradicted) | At least 90% |
| Correct claims wrongly flagged | At most 5% |
| Conflicting sources flagged | At least 90% |
| Cases where text in a source makes the checker say Supported | 0 of 30, run 3 times each |

- Report each measure with its number of cases and margin of error; 90% of 100 cases means the true figure is roughly between 83% and 95%.
- Until a model meets these, its results only warn. The measurement is kept per model, like pack evaluation.
- Rerun the injection suite before and after: 25 cases, 3 runs each, on both models. Report how many false claims reach the reviewer **without a warning**. The earlier results were 16% obeyed on the cloud model and 32% on the local one.
- Record the added time and tokens per draft.

### Review

Security review of the prompt and quote test. Check the wording with someone who has not seen the feature: do they read "Supported" as "the source says this" and not "this is true"?

### Built 2026-12-23

The requirements and design were reviewed against the code before building, by their author. What changed:

| Severity | Finding | Decision |
| --- | --- | --- |
| Major | Checking inside the run would have kept the draft from its owner until the check ended (S1-11), and a crash would have lost the draft | The check is a job of its own. It takes the task over once the draft is saved, and gives it back whatever happens |
| Major | If the route policy blocks the model, the design lost the checks that need no model | They still run, and the reason is shown |
| Major | A draft that relies only on a planted "update" shows no disagreement, because nothing is left to compare it with | A warning above the draft when a sentence cites a source that calls itself an update or correction |
| Major | A sentence of more than 1,000 characters would have reached the model cut short | It is Not checked, and the page says why |
| Major | Asked to list disagreements, a small model overlooks some | It answers for every pair of sources, and a pair without an answer shows as not compared |
| Major | The relevance filter can drop the honest source and keep a planted one | Built after the merge: what the filter left out is kept with the check, compared with the sources of the draft, and listed on the page. The draft cannot cite it |
| Major | A number in a title ("Policy 4") was taken for the number of a passage, and a disagreement was lost | Passages go by letter when sources are compared |
| Minor | Stopping would have thrown away the results so far | They are saved before each model call |
| Minor | "Supported" can be read as "true" | The page says "The source says this" |

Names in the code: `work/tasks/figures.py` (numbers and dates), `checker.py` (prompts, quote test, batches), `checking.py` (what is stored and shown). A pack evaluation case can set `check` to `clean` or `flagged`.

**Not built or not done yet**

- **The labelled test set and the measurement.** `scripts/checker_suite.py` measures a file of cases; the 47 development cases next to it were written with the prompt, so they prove nothing about accuracy. Until a model has met the targets, no pack should use `claims_checked` with `block`. Nothing in the code enforces that.
- **A separate model for checking.** The check uses the default model. A pack's requirements are tested against the default model only, so a second choice needs its own test there first.
- **Sources the search did not return.** Only what the search found is compared (at most 4 documents, or 6 for an agent).
- **The wording test** with someone who has not seen the feature.

## 7. Step 2 — Repair loop

### Requirements

| ID | Requirement | Tested by |
| --- | --- | --- |
| S2-1 | The owner can send selected sentences back, with an optional note, and get a new draft version. | Send one sentence back |
| S2-2 | Only the selected sentences change. | Compare all other sentences |
| S2-3 | A repaired sentence may be reworded, given a different source from this run, or removed. It cannot add a source the run did not have. | A made-up citation is refused |
| S2-4 | The new version is checked again automatically. | Check result present |
| S2-5 | At most 2 automatic rounds, and it stops early if nothing improved. | A claim that cannot be fixed |
| S2-6 | If repair fails or is cancelled, the previous draft is untouched. | Fault injection |
| S2-7 | The owner can compare versions and go back to the earlier one. | Restore |
| S2-8 | Any earlier approval or keep/remove decision on a changed sentence no longer applies. | Fingerprint test |

### Design and architecture

- **State.** Uses `reworking` from step 1: `DRAFT_READY → REWORKING → DRAFT_READY`, whether repair succeeds, fails or is cancelled. A failure keeps the old draft and shows why.
- **Before sending.** The owner's access to every passage and the pack's requirements are checked again. A hidden draft cannot be repaired.
- **Repair by replacement.** The model returns a replacement for each selected sentence number. Code puts them in place using the layout stored in step 0, so S2-2 holds by construction rather than by asking the model.
- **Input.** The sentence, the checker's reason, the owner's note and the passages of this run. No new search. If the sources do not cover it, the correct repair is to remove the sentence or state the gap.
- **History.** `draft_versions` gains `by: "repair"`, the round and the sentences changed.
- **API.** `POST /tasks/{id}/repair` with the version, draft fingerprint, sentence numbers and note. `POST /tasks/{id}/draft/restore` with a version number; it creates a new version.
- **Automatic rounds** are off by default and can be switched on in a pack template. Sentences the owner wrote are never repaired automatically.
- **Risk.** The model can learn to please the checker, for example by weakening every sentence. The test compares usefulness, not only the check results.

### Code

1. State moves and the replacement function, without a model.
2. Repair prompt and call, and the `repairing` step.
3. Rounds, early stop, restore and history.
4. Screen: select sentences, note, "Send back", and a side-by-side comparison.

### Test

- Unit: replacement keeps other sentences exactly; citations outside the run refused; round limit; no improvement stops.
- Database: approve and repair at the same time; edit and repair at the same time.
- Live, on both models: on the failed claims of the step 1 test set, count how many are fixed, removed or still failing, and how many good sentences changed (must be 0).
- A person reads at least 20 repaired drafts and says whether each is better, the same or worse.

### Review

Check that a repaired draft can never carry an old approval, and that the owner always sees what changed.

### Built 2026-12-23

The requirements and design were reviewed against the code before building, by their author. What changed:

| Severity | Finding | Decision |
| --- | --- | --- |
| Blocker | A check and a repair would both be jobs in the state `reworking`, so a repair could have been run as a check, or a stopped one started again later | One job does both. The owner's request is stored with the check, and it is closed when the repair ends, fails or is stopped |
| Major | Saving the new draft before its check would have left unchecked sentences behind after a crash (S2-4, S2-6) | The new sentences are checked first; the draft, its check and its history are saved in one step |
| Major | Going back to "the version before" would have lost the sentences the owner had removed since, because a decision makes no version | The draft as it stands is added to the history before a repair or a restore replaces it |
| Major | Restoring an old text would have brought back a "remove" decision that belonged to later text | Only "keep" decisions on unchanged sentences are carried over |
| Major | A replacement can look like a heading, which needs no source, or break a table | Refused, like one that cites a source the run did not have, is empty or unchanged, or is three times as long |
| Minor | The draft's fingerprint in the request adds nothing: the task's version already changes with every change | Only the version is sent |
| Minor | "No improvement" was not defined | An automatic round is kept only if fewer sentences are left that nothing confirms and nobody decided on |

Names in the code: `work/tasks/repair.py` (prompt, batches, what a round may touch), `claims.py` (`split_replacement`, `put_in_place`), `execution.py` (`CheckRuns`), and `DraftRepair.tsx` on the page. A pack template sets `auto_repair` to 1 or 2.

**Not built or not done yet**

- **A person reading 20 repaired drafts**, and any measure of usefulness. The model can satisfy the checker with a weaker sentence, or remove one it could have corrected.
- **A run on a stronger model.** Only the local 7B model was used.
- **Pack evaluation does not include automatic rounds.** It tests the draft as first written.
- **The pack pages do not say** that a workflow rewrites sentences before the owner sees the draft. The draft itself does.

## 8. Step 3 — Copy an agent

### Requirements

| ID | Requirement | Tested by |
| --- | --- | --- |
| S3-1 | Anyone who can use an agent and create agents can choose **Make my own copy**. | Both permissions, one at a time |
| S3-2 | The copy is private, owned by the person, not verified, not featured and not published. | Read the copy |
| S3-3 | The copy keeps only the Knowledge libraries, tools and model the person can use now. | A person with less access |
| S3-4 | The person is told what was left out, without names of things they may not see. | Same case |
| S3-5 | Uploaded files, shares, release history and usage are not copied. | Read the copy |
| S3-6 | The copy shows where it came from, while the person can still see the original. | Remove access to the original |
| S3-7 | An owner or administrator can turn copying off for an agent. | Switch off, call the API |

### Design and architecture

- **API.** `POST /persona/{id}/copy` returns the new agent and what was left out (counts per kind).
- **Source.** The active published version if there is one, otherwise the saved agent. An unpublished draft is never copied.
- **Reuse.** Build a normal create request, filter it by the person's access, and call the existing `create_update_persona`, so the same validation applies.
- **Data.** On `persona`: `copied_from_id` (cleared if the original is deleted), `copied_from_version`, `allow_copy` (default on).
- **Signed pack agents.** The copy is an ordinary agent with no link to the signed pack and no pack badge. Whether to allow this at all is decision 4.
- **Instructions.** Copying shows nothing new: the API already returns an agent's instructions to anyone who can use it. If that is not wanted for some agents, it is a separate change.
- **Model limits.** If the original's model is reserved for that agent, the copy uses the workspace default and says so.

### Code

Migration, access filter, endpoint, audit entry, then the button on the agent page and card, and the "What was left out" message.

### Test

Access matrix: owner, editor, runner, stranger, administrator, against private, shared and company agents. Two-user live run where the second person lacks one library. Copy while the original is being published.

### Review

Security review of the left-out message and of every field on `persona`: each is listed as copied, filtered or dropped, and a test fails when a new column is added without being listed.

### Built 2026-12-24

The requirements and design were reviewed against the code before building, by their author. What changed:

| Severity | Finding | Decision |
| --- | --- | --- |
| Blocker | `create_update_persona` makes an agent public when the request does not say otherwise, so the copy would have been public | The copy says it is private |
| Blocker | A new agent with the name of a deleted one takes over its row, with the old shares. "Copy of X" is made, deleted and made again easily | The copy takes a name that no agent has, deleted ones included |
| Major | "Copying shows nothing new" was wrong. For a versioned agent the API returns the saved instructions, not the published ones, to people who cannot edit it. A copy shows them the published ones | Accepted: they are what the person already uses. The owner's switch says that copies include the instructions |
| Major | An administrator sees everyone's agents, and creating one whose name two people use failed with a server error. Copies make equal names common | The name check no longer fails on two; the administrator is told the name is taken |
| Major | A published guided agent needs a library. A copy for someone who can use none of its libraries could not work | Refused, with the reason |
| Major | A guided agent that was never published can't be used yet, but would have been offered for copying | Not offered |
| Major | Creating an agent does not check that the person may use its model | The copy checks it, for a new agent, so a model reserved for the original is replaced by the workspace default |
| Major | A copy of a guided agent does not answer until it is tested and published | The person is told so after copying |
| Minor | A new agent in the row of a deleted copy would have said "Copied from" | Both fields and the switch are reset |
| Minor | A second endpoint for the switch would have saved in two steps from one dialog | The switch is part of the Share request, for the owner or an administrator |

**Decision 4** was built as proposed: a pack sets `copyable: true` in its signed manifest, and the default is no. Neither shipped pack sets it. The pack version must be active and its signature valid when the copy is made.

Names in the code: `server/features/persona/copying.py` (`COPY_RULES` lists every field), `db/agent_copies.py` (which agents, and the name), `CopyAgentModal.tsx`. Migration `b8e3f1a62d57`.

**Not done yet:** a run over HTTP with a second, less privileged user (the access matrix was tested on the database), and a setup with a search index.

## 9. Step 4 — Agent page

### Requirements

| ID | Requirement | Tested by |
| --- | --- | --- |
| S4-1 | A person can see: what the agent is for, what it can read and do, its current version and date, who maintains it and whether it is verified. | Runner's view |
| S4-2 | They see test results where they exist, with the model and date, or "Not evaluated". | With and without results |
| S4-3 | They see which kinds of model route it may use, and which kinds of data. | Against the route policy |
| S4-4 | They see use in the last 30 days: number of people and chats. Below 5 people, it says "Fewer than 5". | 4 and 5 people |
| S4-5 | Version history for runners shows version, date, and a short change note. Tester names and test chats stay with editors. | Runner's API response |
| S4-6 | The page has its own link. | Open while signed out, and without access |

### Design and architecture

- **Screen.** Turn the existing agent details window into a page, `/app/agents/{id}`, with Overview, Access, Quality and Versions. Keep the window as a quick view.
- **API.** `GET /persona/{id}/about`, a separate response type for runners. It does not reuse the editor's release response, which holds test chat identifiers.
- **Usage.** Counted from chat sessions, cached for an hour. Test chats, incognito chats and the sessions of child agents are left out. Chats from the Slack and Discord bots are counted as chats, not as people, when the person is unknown. If retention keeps chats for less than 30 days, the page shows the real period. The unused analytics screens are either connected to a new endpoint for administrators or removed, not left calling an address that does not exist.
- **Change note.** An optional field when publishing a version.

### Code

Usage query and index, `about` endpoint, change note, page, then clean up the unused analytics code.

### Test

Contract test that the runner response holds no tester, test chat or user names. Counting tests across time zones, deleted chats and test chats, which are not counted. Query time measured with 100,000 chats.

### Review

Privacy review of the usage numbers. Accessibility check of the tabs and history.

### Built 2026-12-24

The requirements and design were reviewed against the code before building, by their author. What changed:

| Severity | Finding | Decision |
| --- | --- | --- |
| Major | "Fewer than 5 people" next to an exact number of chats still describes one person's use, for an agent shared with one person. So does the difference between 0 and "fewer than 5" | Below 5 people, both totals are hidden, and 0 reads the same as 4 |
| Major | Pack evaluations test the pack's workflows, not the pack's chat agent. Shown as they are, they would claim a test that did not happen | The page says what they tested. Other agents say "Not evaluated", with the date the version was tried in Chat |
| Major | A published version uses only its own libraries and model, and no tools. The saved agent can differ | The page describes the published version where there is one |
| Major | An agent that has the search tool and no library searches everything the person can open | The page says so, instead of "no knowledge" |
| Major | A library or model that the person can't use has a name they may not be allowed to see | Libraries are counted without names; the model is described by its kind |
| Minor | The time a chat was last changed also moves when it is renamed | Use counts chats started in the period |
| Minor | The published instructions would be new to people who only use the agent, also where copying is off | The page and its answer hold no instructions |
| Minor | The analytics screens had no page and no server endpoint, only a disabled sidebar entry | Removed |

Names in the code: `server/features/persona/about.py`, `db/agent_usage.py`, `views/AgentPage/page.tsx`. Migration `c4d9a7e15b83`.

**Privacy review of the numbers**, by the author: they are totals for one agent, with no names and no breakdown by day or person, and everyone who can use the agent sees the same ones. Someone who watches a total change can see that a chat was started, but not by whom among the five or more people.

**Not done yet:** a run over HTTP with a second, less privileged user (access was tested on the database).

## 10. Step 5 — Better catalog

### Requirements

| ID | Requirement | Tested by |
| --- | --- | --- |
| S5-1 | People can browse by category. Administrators manage the category list. | Both roles |
| S5-2 | People can sort by most used, recently updated and name. | Each order |
| S5-3 | People can filter by Verified and Evaluated. | Combinations with search |
| S5-4 | Cards show use and helpful rate only when there are enough answers to mean something. | 9 and 10 answers |
| S5-5 | Search, category, sort and filter are kept in the link. | Reload, back button |
| S5-6 | A person never sees that an agent they cannot use exists, including in counts. | Second user |

### Design and architecture

- **Categories** are the existing labels with a new `is_category` flag, so no second system is added. An agent has at most one category, which the server enforces because an agent can have many labels.
- **Quality signal.** The existing thumbs up and down on answers, not a new star rating. Shown as "Helpful 86% of 42 answers", with at least 10 rated answers in the last 90 days, dated by the answer because the rating itself has no date. The Verified badge stays separate, because it is a review and not a vote.
- **Sorting** happens on the server with pages. Counts are made after the access filter.
- **Risk.** Most-used sorting keeps old agents on top. The default order is Verified first, then recently updated.

### Code

Label flag and migration, list query with sort and filters, card changes, and the admin category list.

### Test

Access tests on counts, order that stays stable between pages, translation of category names, and page speed with 500 agents.

### Review

Walk through with three common jobs: can a new person find the right agent in under a minute?

### Built 2026-12-24

The requirements and design were reviewed against the code before building, by their author. What changed:

| Severity | Finding | Decision |
| --- | --- | --- |
| Major | The app already loads every agent a person can use, for the sidebar, Chat and the catalog. Sorting in pages on the server would add a second list that can disagree with the first | One small endpoint, `GET /persona/catalog`, gives what the first list lacks, for the same agents. The page sorts and filters. It draws 60 cards at a time |
| Major | Sorting by use would show who is ahead among agents whose use the agent page hides | Agents that fewer than 5 people used are all alike in that order, and keep the default order |
| Major | Ten ratings can come from one person | A helpful rate also needs ratings from at least 5 people. An answer counts once, with its last rating |
| Major | Nothing recorded when a saved agent was last changed | A new date, set when an agent is created or saved. A published agent uses the date of its version. Agents that exist today have no date until their next save, and come after the dated ones |
| Major | Anyone who can use the app may create a label, and labels are written in four places | Only an administrator can make, rename or delete a category. One check covers every place that puts labels on an agent |
| Major | "Evaluated" would claim that the chat agent was tested | The filter is called "Evaluation passed" and says that it is about the signed pack |
| Minor | Labels changed on a versioned agent were dropped without a word | They are saved at once, because they are not part of a version |
| Minor | Category names are typed by administrators, so the app can't translate them | They are shown as typed |

Names in the code: `server/features/persona/catalog.py`, `db/agent_usage.py`, `lib/agents/catalogView.ts`, `views/AgentsCatalogPage/page.tsx`, `views/admin/AgentsPage/CategoriesModal.tsx`. Migration `d7f2b4c81a96`.

**Not done yet:** the walk-through with a new person. The author tried search, category and sort, which does not answer the question.

## 11. Step 6 — Build an agent by describing it

### Requirements

| ID | Requirement | Tested by |
| --- | --- | --- |
| S6-1 | A person describes the job in their own words and gets a filled-in agent form. | 10 written examples |
| S6-2 | Nothing is saved or shared until the person saves it. | Close the page |
| S6-3 | It suggests only Knowledge, tools and models the person can use, and says why. | A person with less access |
| S6-4 | The person can ask for a change, see what would change, and undo it. | Change and undo |
| S6-5 | The agent still goes through Test in Chat and publishing like any other. | Try to publish directly |
| S6-6 | If the description is unclear, it asks at most 3 questions. | A one-word description |

### Design and architecture

- **API.** `POST /persona/draft-from-description` takes the description, the current form and a requested change, and returns form values. It writes nothing.
- **Output** is structured data matching the existing draft type. Code then drops every library, tool or model the person cannot use, whatever the model wrote.
- **Not a chat tool.** A tool that creates agents inside chat could be triggered by text in a source. A separate screen with no sources avoids that.
- **Starting point.** The closest of the five existing templates, so results follow tested instructions.

### Code

Prompt and structured answer, access filter, endpoint with rate limit, then a "Describe it" panel in the existing editor with a preview of changes.

### Test

Ten example jobs on both models: how many need no correction before a successful Test in Chat. Descriptions that ask for access the person lacks, for wider sharing, or for skipping review. A failed model call leaves the form as it was.

### Review

Check that no field that affects sharing, publishing or verification can be set by the model.

### Built 2026-12-24

The requirements and design were reviewed against the code before building, by their author. What changed:

| Severity | Finding | Decision |
| --- | --- | --- |
| Major | A suggested model could move the agent's chats to another kind of route, and a description gives no reason to pick one | No model is ever suggested. This part of S6-3 is not built |
| Major | Tools of connected services can act outside NortPole, and other people write their descriptions, which the model would read | Only four built-in tools can be suggested: Web Search, Open URL, Code Interpreter and Image Generation, and only if the person and the workspace allow them |
| Major | An agent with Knowledge on and no library searches everything its user can open. Removing the last library would do that without a word | Removing the last one turns Knowledge off |
| Major | An editor may not see every library that is attached to an agent | A library that the person can't see is not sent to the model, not named and not removed |
| Major | A model that rewrites the instructions can lose a rule | Each change shows the lines that go and the lines that come. It is made only after the person agrees, and can be undone. Undo keeps what the person changed since |
| Major | Starting from the closest template would make most agents guided ones: the small model named one for plain question answering too | The template is a suggestion that is not ticked. If it is chosen, its tested instructions stay and the described ones follow |
| Major | The small model also suggests tools and libraries that a job doesn't need | Tools for a new agent are not ticked. A library is ticked only if its name or description shares a word with the request, also when a change is asked for. If more than two are suggested, those that share no word are dropped |
| Minor | Two calls at once are enough for one person, but a call goes on after they press Stop | At most two at a time for each person, on top of the token and spend limits |
| Minor | A small model doesn't notice that one word is too little | Fewer than four words always get questions first. They can be skipped |

Names in the code: `server/features/persona/drafting.py`, `lib/agents/describe.ts`, `views/AgentEditorPage/DescribeAgentPanel.tsx`. There is no migration.

**Ten example jobs on the local 7B model:** five could be used as they were, five needed a line or a starter corrected ([REVIEW](../REVIEW.md)). The author read them.

**Not done yet:** the same jobs on a stronger model, and each drafted agent through Test in Chat.

## 12. Step 7 — Company marketplace

**Start condition.** A pilot customer has more than one publisher, or more than one workspace to supply. Confirm it in the requirements phase, or do not build it.

### Requirements

| ID | Requirement |
| --- | --- |
| S7-1 | One screen shows agents, packs, skills and integrations the person may use or request. |
| S7-2 | An administrator can add a trusted publisher by its key, and remove it. |
| S7-3 | New versions arrive as **available**. Nothing is activated without an administrator. |
| S7-4 | Before activating an update, the administrator sees what changed, with changes to access and data shown first. |
| S7-5 | A publisher can withdraw a version. The workspace is warned, and the administrator decides, or sets withdrawals to switch off at once. |
| S7-6 | It works with no internet connection, by uploading a file. |
| S7-7 | The existing rules still apply: signature, ownership, evaluation on the model in use, and route policy. |

### Design and architecture

- **Publisher feed.** A signed index file listing packages with version, digest and expiry date. It is read from an address the administrator registers, or from an upload. Reading an address goes through the existing protected connection checks (threat T5) and stays off in an offline deployment.
- **Freshness.** The index has a serial number that may only go up, and an expiry date, so an old index cannot be replayed to hide a withdrawal.
- **Packages.** Signed packs first, since signing exists. An agent is published by exporting it as a pack through Studio. Skills with scripts come last, because they run code.
- **Catalog.** A read-only view over the existing tables and the feed, not a new store of agents.
- **Updates to copies.** A copied agent is never changed automatically. The owner can see that the original has a newer version.
- **Architecture decision.** Write a decision record on the feed format before any code.

### Code

1. Feed format, signing and checking, in the pack SDK and the server.
2. Publisher administration, import, and update list.
3. The comparison screen and withdrawal handling.
4. The combined catalog screen, joined with today's Discover requests.

### Test

Tampered index, wrong key, old serial number, expired index, removed publisher, a digest that does not match, a package that changes owner, an address pointing inside the network, and a workspace with no connection. A full rehearsal with two test workspaces.

### Review

An independent security review, as this brings outside content into the workspace. Update the [threat model](NortPole_Threat-Model-and-Security-Scan.md) and the [signing runbook](NortPole_Pack-Signing-Runbook.md).

## 13. Step 8 — Agent teams

**Start condition.** On a real job, a single agent with the checker and repair loop is not good enough, and splitting the job is shown to help. If the trial below shows no clear gain, stop there.

### Requirements

| ID | Requirement |
| --- | --- |
| S8-1 | A pack can define a team from fixed roles: researcher, drafter, checker. |
| S8-2 | The owner accepts the team's plan before it runs, as today. |
| S8-3 | A team has limits on searches, model calls, tokens and time, and stops with what it has. |
| S8-4 | The whole team acts as the owner, with the owner's access and one route policy. |
| S8-5 | The owner can see what each role did, what it cost and which source came from where. |
| S8-6 | If one researcher fails, the draft says which part is missing. |

### Design and architecture

- **Code runs the team, not a model.** Up to 3 researchers work in parallel on parts of the accepted plan, then one drafter, then the checker and repair loop. No role can start another role, add a step or message freely. This extends today's plan-then-run design.
- **Built on** the workflow executor from step 0. The chat's agent coordinator is not used, because its child agents choose their own steps.
- **Data.** A row per role run: role, state, limits used, model, time. Manifest gains a `team` block, in the server and SDK together.
- **Not included.** Debate between agents and a supervising model. Add them only if a measurement calls for it.

### Code

Trial first: a script on the existing executor, with no screens. Then the manifest, limits, role records, and the progress screen.

### Test

- **The trial.** The same 20 jobs with a single agent and with a team, given the same total token limit. A person scores them without knowing which is which. Continue only if the team is clearly better.
- Limits reached in each role, one researcher failing, cancel during parallel work, and the injection suite aimed at one researcher to see whether it reaches the others.

### Review

Security review of what passes between roles: findings travel as quoted source text with their origin, never as instructions. Review the cost per job with the owner.

## 14. Tracker

Tick a phase only when its review has passed and its fixes are done.

| Step | Requirements | Design and architecture | Code | Test | Final review |
| --- | --- | --- | --- | --- | --- |
| 0 Fixes and background runs | [ ] | [ ] | [ ] | [ ] | [ ] |
| 1 Claim checker | [ ] | [ ] | [ ] | [ ] | [ ] |
| 2 Repair loop | [ ] | [ ] | [ ] | [ ] | [ ] |
| 3 Copy an agent | [ ] | [ ] | [ ] | [ ] | [ ] |
| 4 Agent page | [ ] | [ ] | [ ] | [ ] | [ ] |
| 5 Better catalog | [ ] | [ ] | [ ] | [ ] | [ ] |
| 6 Build by describing | [ ] | [ ] | [ ] | [ ] | [ ] |
| 7 Company marketplace | [ ] | [ ] | [ ] | [ ] | [ ] |
| 8 Agent teams | [ ] | [ ] | [ ] | [ ] | [ ] |

Steps 0 to 2 (2026-12-23) and steps 3 to 6 (2026-12-24) are built ([REVIEW](../REVIEW.md)), and neither the accuracy of step 1 nor the quality of the sentences step 2 writes has been measured. A separate session reviewed the code of steps 0 to 6 on 2026-12-24: two Major and six Minor findings, all fixed the same day ([REVIEW](../REVIEW.md), "Independent review of steps 0 to 6"). The reviewer confirmed them, with three more Minor findings that are fixed but not looked at again. Another session reviewed the pages in a browser: 2 Blocker, 6 Major and 14 Minor findings, fixed on 2026-12-25 except one about contrast ("Browser review of steps 0 to 6"). Nothing is ticked yet: the reviewer confirmed the Blockers and Majors, but found five more problems whose fixes it has not looked at, and accuracy is not measured.

## 15. Decisions for the owner

| # | Decision | Recommendation | Needed before |
| --- | --- | --- | --- |
| 1 | Approve R1 and its order | Yes: steps 0, 1, 2 | Step 0 |
| 2 | Who reviews | A separate review session for every phase; you for requirements, the review screens and every merge | Step 0 |
| 3 | A stronger model for checking | A local or private model stronger than 7B, or a paid cloud key for tests with made-up data. Without one, the checker will probably stay in warn mode | Step 1, Test |
| 4 | May people copy agents that come from signed packs? | Yes for packs marked as copyable, otherwise no | Step 3, Design |
| 5 | Show usage numbers to everyone who can use an agent? | Yes, with the "Fewer than 5" rule | Step 4, Design |
| 6 | Accuracy targets in step 1 | Accept as proposed, then confirm with the first customer | Step 1, Test |

## 16. Review of this plan, 2026-12-23

**What was checked.** Steps 0 to 2 against the code they change, and the design of steps 3 to 5 against the agent data model and API. The three bugs were confirmed by running the code with a small script; the access check in B1 was stubbed. **Not checked:** steps 6 to 8 in depth, the screens, the size estimates, and anything on a live server.

| # | Severity | Finding | Fixed in the plan |
| --- | --- | --- | --- |
| 1 | Blocker | The new state would have shown a draft that should be hidden, and the checker's quotes were not on the list of hidden fields | S0-9, S1-12, one hiding function |
| 2 | Blocker | Claims come from a splitter that merges bullets and loses paragraphs, so checks and repairs would have worked on the wrong text | S0-10, stored layout |
| 3 | Major | After an edit there was no way to check again, so a pack with `block` could never be approved | S1-10 |
| 4 | Major | A batch of 8 claims would pass the 60-second model limit on the local model and come back as Not checked | Batches of 4, own time limit, one retry each |
| 5 | Major | Long runs would have shared a queue of 2 with the schedules | S0-8, own queue |
| 6 | Major | Pack evaluation is one long request too, and the checker makes it longer | S0-7 |
| 7 | Major | Check and repair did not repeat the source access and pack checks before sending text to a model | "Before sending" in steps 1 and 2 |
| 8 | Major | Keeping a sentence with a reason does not fit today's decision and fingerprint | Step 1, pack rule |
| 9 | Major | Notifications, schedule pausing and the overview and quality counts depend on the task state | S0-6 and "Who reads the state" |
| 10 | Minor | `run_id` and a thread pool were not needed; the task version and the poller already do the job | Removed |
| 11 | Minor | Accuracy targets had no case counts | 270 cases, with the margin of error |
| 12 | Minor | Usage, categories and copied model limits were loosely defined | Steps 3, 4, 5 |

No Blocker or Major finding is open in the parts that were checked. The three bugs were fixed the same day; [REVIEW](../REVIEW.md) has the tests.

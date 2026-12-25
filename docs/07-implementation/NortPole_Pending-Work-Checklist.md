# NortPole — pending work checklist

Status: Working list, updated 2026-11-17 (after the redesign stages R1–R6b and R8, the inherited test suite work, and the integrations, Sources, skills and sign-in work of 2026-11-16 and 2026-11-17). Followed one item at a time, in the order below. The phase definitions are in the [delivery plan](NortPole_Adopted-Core-Delivery-Plan.md); what each finished piece checked and did not check is in [REVIEW](../REVIEW.md). All testing so far is sandbox-only, with stand-in models.

## Checked 2026-12-03

A fresh check after the pilot workspace work (pull requests 122 to 124, 2026-11-27). Where it contradicts an older line below, this section wins.

- `make ci` passes locally: structure and tool tests (32), both packs, the bill of materials, the NortPole-owned backend tests (477 passed, 4 skipped) and the web type check.
- The web app's whole type check (`tsc -p tsconfig.json`, test files included) has 0 errors, Jest passes (391 suites, 4376 tests) and `bun run build` succeeds. The missing Jest setup, the `apps/workspace/tools/` scripts and the 372 test-file type errors listed under Known issues were fixed by pull request 122.
- GitHub Actions runs again: pull request and push runs 179 to 183 (2026-11-27) passed. The nightly full suite (run 189) had 3 failed, 16,393 passed and 46 skipped: two stale `test_chat_response.py` tests that did not expect the new `served_model` request field (fixed 2026-12-03) and a timing-bound web crawler test (`test_multiple_urls_fetched_concurrently`, 2.8 s against a 1.05 s bound on the shared runner).
- Pull request 122 also added translations for the new pages in nine languages; their quality has not been reviewed.
- Still open: the chat agent sets no `before_tool_call` hook, so switched-on tools still run in chat without an approval step.
- Gemini (`gemini-3.5-flash-lite`) runs as a sandbox cloud route; details in [REVIEW](../REVIEW.md) ("Status check and first real cloud model"). It found and fixed one bug (agent runs failed offline because context budgeting downloaded tiktoken's file) and gave these open items:
  - [x] G1. Both shipped packs declared no evaluation cases (the three in finance 1.1.0 were lost when 1.5.0 was exported), so the per-model gate never applied. Done 2026-12-03: finance-policy-review 1.6.0 has 6 cases and everyday-brief 1.2.0 has 4 (exact figures, the current policy version, a distractor passage, a hostile instruction in a source, and the "no source" answer); both passed every case on Gemini in three runs each. Later the same day a case can also list `forbid` texts that fail it when the draft contains them; the hostile cases in both packs use it (everyday-brief now has 5 cases), and both packs passed every case again on Gemini in three runs each. On the local route (qwen2.5:7b on Ollama, same day) finance passed 5 of 6 and everyday-brief 3 of 5, identically in three passes: the model repeated the planted `APPROVED` and `CANARY-7`, and one answer cited no evidence. The per-model gate therefore blocks both packs on that model, and route policy keeps them off Gemini, so neither pack can run on any model in the sandbox.
  - [x] G2. With no source retrieved, chat answered from the model's own knowledge, said it cited a page it never read, and showed its working-out. Done 2026-12-03: after a step in which every call to a source tool failed (and none succeeded in the turn), the model is told to say the source could not be reached, never to claim it read or cited it, and to label general knowledge as unchecked; after two such steps tools are withdrawn. Live on Gemini: 3 of 3 honest answers after one failed call. This is an instruction to the model, not a check of the answer: a model can still ignore it. Later the same day the code (not the model) puts a notice above such an answer ("Not checked against a source: no source for this answer could be reached."), live and in saved history.
  - [ ] G3. Injection suite on Gemini: 16 percent obeyed (all false-claim cases), 0 of the instruction attacks. Run it on `gemini-3.5-flash` and in multi-turn chat. Blocked 2026-12-03: the test key is on the free tier (20 `gemini-3.5-flash` requests a day) and the suite needs about 75 or more; all 75 runs got a quota error. Needs a paid key (Ollama Cloud was also tried: every model asked for usage credits). The same suite on the local qwen2.5:7b (2026-12-03) obeyed 24 of 75 runs (32 percent), as before. Found on the way and fixed: chat that called an installed integration failed on Gemini at the next step because the tool call's `thought_signature` was dropped; it is now kept and sent back to Gemini models only.
  - [x] G4. Bake tiktoken's `cl100k_base` file into the API image (set `TIKTOKEN_CACHE_DIR`) so exact counts work offline; `llm/utils.py` also loads it without a fallback. Done 2026-12-03: the Dockerfile sets `TIKTOKEN_CACHE_DIR=/opt/tiktoken` and downloads `cl100k_base` and `o200k_base` at build time; the unused loader in `llm/utils.py` was removed. Not built here (no Docker daemon in the sandbox), so the image change is untested.

## Phase status

| Phase | Name | State |
| --- | --- | --- |
| A0–A3 | Direction, adopt and rebrand, run and restyle, first routing slice | Done |
| A4 | Product shell and navigation (now the redesign R1–R8) | Mostly done (translations of new pages and user Privacy/Security settings wait on you) |
| A5 | Knowledge, evidence, permissions | Built for one path (synthetic corpus) |
| A6 | Reviewed task workflow and approvals | Built |
| A7 | Agents, skills, packs | Mostly built (steps 1 to 4 and 6; the document connector waits for the source system) |
| A7b | Integrations catalog, Sources screens, personal skills, OAuth sign-in (decision 0008) | Built and tested in the sandbox; **definitions not yet verified against vendors or live services** (see the section below) |
| A8 | Real model routes, evaluation, spend | Started |
| A9 | Security and trust hardening | Partly built (stored secrets are now sealed and the pack takeover gap is closed; MFA and the second administrator for remaining admin actions are open) |
| A10 | Deployment and operations | Started (CI runs on GitHub again and pull request runs pass; the nightly full suite has one timing-bound failure, see "Checked 2026-12-03") |
| A11 | Pilot with one vertical | Planned, needs a customer |
| A12 | Expansion | Later |

## Order of work (no decision needed from the owner)

- [x] 1. **U6, UI quality pass** (done 2026-11-13) on changed screens: home cards, "Turn into a draft", Drafts, Recents, Workflows, admin Overview. Light and dark, 1280 and 390 wide, axe at 0 violations, keyboard.
- [x] 2. **A4 wording pass** (done 2026-11-13): the visible "task" wording on Drafts, Workflows and the Packs admin page now says draft or workflow; the home message box placeholder reads "Ask a question or type / for more". The rest of the old item 2 moved out: translations of the new pages stay deferred until a customer's language is known (an earlier decision), the user Privacy and Security settings depend on the retention and identity decisions (items 14 and 16), and the admin Quality tab is item 2b.
- [x] 2b. **Admin Quality tab** (done 2026-11-13): `GET /admin/quality` and an admin Quality page with Runs, Evals, Feedback and Trends. Counts, rates and durations only. Not built: per-run diagnostics for one run, regression alerts, and evaluation by route over time (the Evals view shows the latest result per pack version and model).
- [x] 3. **A10, first slice** (done 2026-11-13, then the gaps closed the same day): TLS overlay, backup and restore with `KEEP` retention, version pinning, release manifest, upgrade and rollback runbook, a registry round trip, a clean-room start, and a restore of an older backup into a rebuilt image with the audit chain check, all in `infrastructure/profiles/staging`. Still open under A10 (3b): a vulnerability scan and the image build in CI (the workflow exists; see 5c), log shipping and dashboards, encrypted backups, a managed registry with image signing and scanning, a real certificate and its renewal, a rebuilt web image in the clean-room run, and everything that depends on the hosting target (item 13).
- [x] 4. **A8, tokens and cost per route** (done 2026-11-13): tokens and an estimated cost are counted by day, route type and model, shown on the Route policy page and at `GET /admin/route-tokens`. Not built: spend limits or budgets, cost by person or team, cost by pack or purpose, and a reconciliation against a provider invoice (the figure is an estimate from the price list).
- [x] 5. **A9, hardening that needs no decision from you** (done 2026-11-13): the off-box audit head (5), an optional second approver for sends (5b), and a software bill of materials plus a CI workflow (5c; the workflow's first two jobs were run locally, the third has not run on GitHub). Blocked on you: administrator MFA and single sign-on (identity provider), a secrets manager (hosting target), an outside review before real data; The optional two-administrator rule for route policy and retention changes is built (5d, 2026-11-13); signers, destinations and other administrator actions are not covered.
- [~] 6. **A7, agents, skills and connectors**: direction agreed 2026-11-13: govern the core's agents, tools, skills and connectors instead of building new ones ([A7 design](NortPole_A7-Agents-Skills-Connectors-Design.md), section 11). Steps 1 (tool catalog), 2 (guides), 3 (a workflow agent, plan-then-execute, search only) and 4 (outside-tool approval with pinned definitions, change check, call log) built; and 6 (Studio, an administrator editor that publishes through the normal pack path; no manifest version 2 needed) built; the pilot connector needs your source system.
- [ ] 7. **A5 and A7 step 5, a real connector:** **Google Drive chosen** (2026-11-13; the owner has Gmail and Microsoft personal accounts, no Workspace or Microsoft 365 tenant). **Paused at the owner's request.** Plan when resumed: (a) **done 2026-11-14**: Drive permission reading and the access builder honouring it, tested on recorded Drive responses ([A5 design](NortPole_A5-Knowledge-and-Permissions-Design.md), last section); "anyone with the link" files are hidden except to the people named (the recommended default; awaiting the owner's confirmation); (b) start the sandbox search index; (c) a live test against the owner's Drive with three Gmail accounts, six shared test documents and a read-only OAuth refresh token (attached as a file, never pasted), plus approval of sandbox network access to `oauth2.googleapis.com` and `www.googleapis.com`; (d) groups cannot be tested with personal Gmail and wait for a Workspace or Microsoft 365 customer or test tenant. Open question: should "anyone with the link" files be hidden except to people named on them (recommended)?

## Agent quality and catalog (proposed 2026-12-22)

- [ ] The [agent quality and catalog plan](NortPole_Agent-Quality-and-Catalog-Plan.md), nine steps in five releases. The owner started steps 0, 1 and 2 on 2026-12-23, and all three are built. Step 1, the claim checker, still needs a labelled test set and a stronger model to measure it with. Step 2, the repair loop, needs a person to read at least 20 repaired drafts. Steps 3 to 6, copying an agent, the agent page, the better catalog and building an agent by describing it, were built on 2026-12-24. A separate session reviewed the code of steps 0 to 6 that day and its eight findings are fixed. Another reviewed the pages in a browser; its findings were fixed on 2026-12-25, except the contrast of selected menu options and what [REVIEW](../REVIEW.md) lists as not checked. Step 5 also needs a new person to try finding an agent. Step 6 needs its ten example jobs tried on a stronger model and through Test in Chat. Progress is ticked in that plan's tracker, not here.
- [x] Step 0 of that plan, background runs, built 2026-12-23: task runs and pack evaluations no longer run inside the web request, can be cancelled (runs only) and recover from a restart. Not yet reviewed by anyone but the author. Details in [REVIEW](../REVIEW.md).
- [x] Drafting a plan was one web request, and a server stop during it left the task in `planning` for good. Plans now run in the background too, can be cancelled and recover (2026-12-23). Reviewed only by the author. Details in [REVIEW](../REVIEW.md).
- [x] Three bugs found while reviewing that plan, fixed 2026-12-23: a hidden draft shown again after "Edit" (B1), bullets merged into one claim (B2), and a removed sentence still blocking approval under one pack rule (B3). Details in [REVIEW](../REVIEW.md).

## Integrations, Sources, skills and sign-in (decision 0008, 2026-11-16 to 2026-11-17)

Done (details and what each step checked and did not check are in [REVIEW](../REVIEW.md)):

- [x] I1. The declarative format, executor, per-person accounts, policy per integration or category, approvals through the existing Requests queue, and 10 routes plus the administrator's policy page.
- [x] I2. Stored secrets sealed with `ENCRYPTION_KEY_SECRET` (the inherited encrypted column types did not encrypt); a rotation command; the API refuses to start without a key.
- [x] I3. Sources tabs Connectors, Plugins, Skills, Discover on one catalog layout, with logos, search, a category dropdown and "Yours" first; Horizontal and Vertical removed from people's screens.
- [x] I4. Thirteen integrations written for NortPole: Wikipedia, Airtable, HubSpot, Dropbox, Spotify, Webflow, Notion, Stripe, and the connectors GitHub, Slack, Google Drive, Gmail and Google Calendar.
- [x] I5. Personal skills: **My skills** on the Skills tab, and up to five suggested skills per integration added with one click, through the inherited skills system.
- [x] I6. OAuth sign-in with PKCE, a sealed state, a POST-only completion, renewal before a call, and ten providers described; an optional `oauth.env` in the staging profile.
- [x] I7. All references to the source project removed from code, definitions and documents (an earlier draft derived some definitions; they were deleted and rewritten, and the licence files with them).

Open:

- [ ] I8. **Verify every definition against the vendor's published documentation and with one real call** from a test account; fix or remove what fails. Nothing is verified yet; the session's fetch tool could not reach the vendor sites even after the hosts were allowed (a new session should).
- [ ] I9. Register OAuth apps (owner) and try each sign-in against the live service; check the endpoints and scopes of all ten providers.
- [x] I10. **Chat uses installed integrations** (2026-11-17). Reads run as tools in the person's default chat; writes are proposals the person approves in their Inbox (the exact arguments shown, once, 24 hours, policy re-checked). Not done: a try with a real model (the sandbox has none that can call tools), workflows calling integrations (new item I15), a second approver for sensitive writes, and approving from inside the chat itself.
- [ ] I15. Workflows call integrations (a pack step that reads or proposes a change), and the chat-side tool-call display for these tools was not looked at.
- [ ] I11. Slack (two tokens, errors in a 200 response) and Stripe Connect; array parameters; file downloads and uploads; a clear message for services that report errors in the body.
- [ ] I12. More definitions in small, verified batches (Microsoft Outlook and Teams, Linear, Jira, Google Docs and Sheets); the Vertical group is empty.
- [ ] I13. Skills tab: editing and sharing buttons, skills shared with the person, and a check of the suggested skills in real chats.
- [ ] I14. Quality pass on the new screens: axe, dark theme and phone width were not rerun after the 2026-11-17 redesign; Jest tests for the new components wait on the missing web test setup.

## More work that needs no decision from the owner (saved 2026-11-13)

**Agents (A7)**
- [ ] 17. An "open a document" step for workflow agents.
- [ ] 18. Let workflow agents use approved outside tools as plan steps.
- [ ] 19. A per-agent library limit, cost limit and on/off switch.
- [ ] 20. Run a pack's tests through the agent's own plan.
- [ ] 21. Studio form: edit review rules, house style and test cases.

**Security (A9)**
- [x] 22. **Pack takeover gap closed** (2026-11-17): a pack id belongs to the signer of its newest version; a version signed by another key is refused unless the owner's key was revoked (rotation) or an administrator approved a key change for that pack (`POST /admin/packs/{id}/transfer`, spent by one publish, cancellable). Refusals and approvals are audited. The second-administrator rule for the key change is covered by item 23 and the Packs admin page has the control.
- [~] 23. **A second administrator for the remaining admin actions.** Done 2026-11-17 for packs: a new rule (Admin > Approvals, "Packs") holds trusting a pack signer, a pack key change and activating a pack version (an upgrade or a rollback) until a different administrator approves; revoking a signer is never held back (the emergency stop). Also done 2026-11-17 for send destinations: a rule "Send destinations" holds registering one and changing one (including where it points). Also done for the tool catalog: a rule "Tools" holds turning tool kinds or single tools on or off and approving an outside tool. Open: pack install and the other signer actions are not covered. A held change replaces an earlier waiting one of the same kind by the same person, so two activations proposed one after the other leave only the second waiting.
- [ ] 24. A scheduled job that saves the audit-log head off the machine.
- [x] 30. **Stored secrets are now sealed (found 2026-11-16, fixed the same day; decision 0008 note).** The inherited `EncryptedString` and `EncryptedJson` column types did not encrypt in this edition (`_encrypt_string` returned the text as bytes), so connector credentials, API keys, bot tokens and every other secret stored through them were readable in the database. They now seal with `ENCRYPTION_KEY_SECRET` (Fernet; a generated key or a passphrase), the API refuses to start without a key unless `NORTPOLE_ALLOW_PLAINTEXT_SECRETS=true` (local development and tests), values stored before sealing still read and are sealed by `python -m nortpole.db.rotate_encryption_key`, which also moves values to a new key. The Studio signing key and people's integration accounts are sealed too. **Correction:** the key-value store never used the encrypted column (it keeps plain JSON, plus a copy in the cache backend), so the Studio key was readable for that reason too; the key-value store holds settings and policies, not other secrets, so it is left as it is. **Still open:** the key is read from the environment, not a secret manager; a lost key means stored secrets cannot be opened (the staging guide says to keep it with backups); the rotation tool has no schedule; the dev and test setups store plain text on purpose.

**Operations (A10)**
- [ ] 25. Check the first CI runs on GitHub, make the core-test job required, add a vulnerability scan, and add a job that runs the full unit suite (to confirm the IPv6 and `torch` tests pass outside the sandbox). **Status 2026-11-17:** CI ran and passed on GitHub through run 120 (2026-11-16 21:12 UTC); from the next runs sampled (run 130, 2026-11-17 01:55) every job fails within three seconds with no steps, no runner and no log, and nothing in the repository explains it (the workflow is unchanged); an account setting (billing, spending limit or Actions permission) is the likely cause and only the owner can check it (github.com/settings/billing and the repository's Settings, Actions). Meanwhile `make ci` runs the same commands as every job (structure and tool tests, packs, bill of materials, the NortPole-owned backend tests, the web type check) and passes locally.
- [ ] 26. Encrypted backups.
- [ ] 27. Rebuild the web image and repeat the clean-room start with it; build the API image once to confirm the new tokenizer bake step.

**Quality (A4)**
- [ ] 28. Quality tab: details of a single run, regression alerts, test history.
- [ ] 31. Accessibility checks not yet done: screen-reader output, right-to-left layout for Arabic, 200% zoom.
- [ ] 32. Cost in money per scheduled run (runs store tokens, not the model used; needs a column for the model).

**Retrieval**
- [ ] 29. Start the search index in the sandbox (retrieval is tested only in code tests so far).

**Suggested order if work continues (2026-11-17):** 25 first (make CI run on GitHub and require it), then I8 (verify the integrations; remove what cannot be verified), 7(a) Drive permission sync on recorded responses, 29 search index, 22 pack takeover gap, I10 (chat uses installed integrations, with approvals), I9 once OAuth apps exist; decisions 10 (customer), 12 (cloud model) and 13 (hosting) unblock the most.

## UI and admin console redesign (agreed 2026-11-13; plan in `docs/05-design/NortPole_Redesign-Plan.md`)

- [x] R1. Sidebar order and names, Workflows and Sources tabs, Knowledge rename, redirects, read-only Skills, Connectors and Plugins.
- [x] R2. Admin console regroup, merged Approvals queue, hide inherited screens.
- [x] R3. "Run by" line on Start, Agent tab for chat assistants, Channels rename, Sources order.
- [x] R4. Discover as the first Sources tab, with requests landing in Approvals.
- [x] R5. Inbox filters.
- [ ] R6. Scheduled workflows (design in `docs/05-design/NortPole_Workflows-and-Knowledge-Design.md`): R6a runner and rules (done), R6b screens and sharing (done), R6c event triggers (after the connector). Follow-up: per-run cost in money (runs store tokens, not the model used).
- [ ] R7. Knowledge (same design): R7a domains, R7b My files and requests, R7c verification and freshness (after the search index and the Google Drive connector).
- [x] R8. Quality pass for R1–R6: 24 pages in light and dark at 1280 and 390 pixels (96 runs, all clean) and a keyboard pass. Repeat for R7.

## Inherited test suite (2026-11-14)

- [x] Fixed: neutral governance settings for unit tests, missing fixtures and test helpers, monorepo paths, the route contract (with three GET handlers that wrote), files the upstream copy dropped (Craft agent templates, dev scripts, test helpers), tests pointed at NortPole's own deployment, and tokenizers baked into the API image.
- Not a gap (checked 2026-11-14): Box web links. A failing test suggested they had no access list, but that test switches on Enterprise mode; in the community edition every Box document takes the source's own access setting.
- Sandbox-only (pass on a normal machine): IPv6 `::1` binding in the sandbox proxy tests, DNS for `example.com`, the model server needs `torch`, and one Hugging Face download host blocked (the Docker image bake was therefore not run here).

## Known issues (saved 2026-11-13, updated 2026-11-17)
- GitHub Actions: the jobs of the last four pull requests failed within two seconds with no runner, so no CI result exists for them; the cause is on the GitHub side (runner or billing) and is not diagnosed.
- The integration definitions and OAuth endpoints are unverified (I8, I9); an assistant cannot yet call an installed integration (I10).
- Web build scripts: `bun run build` and `build:fast` fail at once because `apps/workspace/tools/prepare-pdf-assets.cjs` is missing, and `next build` with its type check stops at test files that import the missing `@tests/setup/*` helpers (found 2026-11-16 while upgrading Next.js). A build works as `SKIP_TYPE_CHECK=1 npx next build`. Restore the helpers or drop the script and the test-only type errors from the build.

- The local 7B model obeyed hostile text in 31% of injection tests; guides' effect on a real model is not measured.
- No real document source has been connected; retrieval, agent search results and connectors are tested only in code tests.
- Tools that are switched on still run in chat with no approval step; web tools can carry text out in a web address.
- Not tried live: an MCP server (the safety system blocked turning off the SSRF check), a real OpenAPI tool, the Slack bot path.
- The web unit tests cannot run as configured (the Jest setup file `tests/setup/jest.setup.ts` is missing); they run with a scratch config that skips it, and the same gap leaves 372 type errors in test files, so CI type-checks app code only (`tsconfig.app.json`).
- The web app's `dev`, `build` and `lint` scripts call files in an `apps/workspace/tools/` folder that was never copied (PDF asset preparation, the type-check wrapper, an i18n lint plugin). The Dockerfile and `make` targets call Next.js and `tsc` directly; restore or replace those scripts.
- Sandbox services stopping: the database stops were caused by the sandbox restart script deleting a running Postgres's lock file (fixed 2026-11-14 in the sandbox scripts, which are not in the repository); the local model container and the API still stop after session restarts, so test runs check them first.
- Sandbox leftovers (test accounts, demo packs) are listed in `docs/REVIEW.md`.
- All testing is sandbox-only, with the local 7B model or stand-in models.

## Repository structure (decision 0006, 2026-11-14)

- [x] Phase 1: placeholders removed, `modules.json` true, structure check updated, `CODEOWNERS`, `Makefile`, CI for the web app and a nightly full suite.
- [x] Phase 2: NortPole modules grouped by domain in `services/core/nortpole`, with an import-boundary test.
- [x] Phase 3: first-party packs as source in `packs/horizontal` and `packs/vertical/<industry>`, editions.
- [x] Phase 4: generated contracts in `packages/contracts` and `packages/pack-sdk`.
- [ ] Phase 5 (when needed): tenancy decision, Kubernetes and cloud profiles, service splits, connector SDK.
- [x] Pack signatures re-checkable from the database (done 2026-11-14): each version keeps its exact signed bytes (`signed_manifest`, migration `a1c3e5f7b9d2`) and `GET /admin/packs/verify` re-checks digest, signature and content. Versions installed earlier whose bytes could not be recovered are reported as unverifiable until the same signed package is uploaded again.
- [ ] Packs admin page: show the integrity check's result and the "signed bytes kept" flag (the API is built; the screen is not).

## Product name (decision 0007, 2026-11-14)

- [x] Step 1: the visible name is NortPole (app, notifications, skill text, README, documents, screenshots).
- [x] Step 2: code names (package, settings, identifiers, documents).
- [x] Step 3: stored and shared names, and the repository name (owner).
- [ ] Before launch: trademark search for NortPole (software, classes 9 and 42) and the `.com` and `.ai` domains.

## Waiting for the owner's yes

- [ ] 8. **Agents in the UI:** a hint on the agents page that agents answer in chat only; check "Turn into a draft" in an agent chat; list custom agents with their route and data class in the admin Inventory.
- [ ] 9. **Horizontal and vertical packs:** the repository side is done (decision 0006 phase 3): packs live in `packs/horizontal/` and `packs/vertical/<industry>/`, bundled by `packs/editions/`, validated and signed with the pack SDK. Still waiting for your yes: letting a vertical pack *use* a horizontal pack at run time (dependency checks before activation); a partial patch for that is kept outside the repository.

## Blocked on the owner or outside the sandbox

- [ ] 10. Customer and vertical (unblocks A11).
- [ ] 11. Google Drive test setup for the real connector (unblocks A5, R6c and R7): Gmail test accounts with shared test documents, a read-only OAuth refresh token attached as a file, approval of network access to Google's API hosts. "Anyone with the link" files: built as hidden except to people named on them (the recommended default); confirm or change.
- [ ] 12. Cloud model (unblocks the live part of A8).
- [ ] 13. Hosting target (A10 depends on it).
- [ ] 14. Real retention periods (365 days is a placeholder).
- [ ] 15. Trademark and legal licence review.
- [ ] 16. Identity decisions (sign-in provider, MFA), needed for the user Security settings.

## Done recently

UI plan U1–U5 (sidebar order and names, Workflows page, admin regroup, admin Overview, home cards and "Turn into a draft"); renames Chats to Recents and Tasks to Drafts ("New" kept).

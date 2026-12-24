# Changelog

All notable changes. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/)
(below 1.0, minor versions may change behaviour). The top section must carry the version in `pyproject.toml` and a date: `coach dev release-check` enforces it.

## [Unreleased]

## [1.1.0] - 2026-12-24

The database gains migrations 0026 to 0028, applied when the app first opens it (a safety copy is written before). Nothing to change in `config.toml`.

### Added: a daily brief for Horae (`/mcp`)
- The web app can serve Horae's `brief()` tool (contract v1 of horae-dev/plugin-mcp-brief) at `/mcp`, over MCP streamable HTTP (stateless,
  JSON answers). One tool only, `brief`: the finance tools are not reachable there. Off unless the new secret `horae_brief_token`
  (`COACH_HORAE_BRIEF_TOKEN`, or `/run/secrets/horae_brief_token`) holds at least 32 characters; refused under `[privacy] local_only` or `offline`.
- Bearer token compared in constant time, `401` without it, `404` when off; request body capped at 64 KiB, the document at 16 KiB, no
  compression, nothing of the token or the bodies in the logs. Each answer is journaled as `horae.brief` (size only); `coach security audit`
  reports the endpoint (`horae_brief`).
- The brief holds aggregates only: the month's everyday spending and budget statuses (headline), alerts for an expired consent or a bank that
  keeps failing to sync (`crit`), a consent about to expire, a failing sync and a budget over its envelope (`warn`), a budget on course to
  overrun (`info`), tasks to renew a consent, categorise uncategorised transactions, check unsure labels, review proposals and answer open
  questions, and links into the app (`[ui] allowed_hosts`). Never a transaction, merchant, bank, account, person or IBAN; a child's money is
  left out of the totals. Stable hashed keys, the privacy guard on every text and the vendored v1 schema checked before it is sent.
- Docs: `docs/horae.md` (what it holds, how to turn it on, the Traefik router for `/mcp` without the SSO middleware).

### Added: accepting a memory proposal in the web app (opt-in)
- `[ui] accept_proposals = true` gives adult logins an Accept button under a proposal's diff (`POST /proposals/{id}/accept`). Off by
  default: the API answers 403 and the page shows the terminal command, as before. Instruction-like fields and a file changed since the
  proposal must be ticked; every accept is recorded as `ui:<login>`; a child login is always denied; reverting stays terminal-only.
  `coach security audit` warns when it is on together with `allow_remote` (`ui_accept_proposals`).
- A merchant question opens that merchant's transactions, and the question about counterparties that may be people opens the review page
  filtered on them (`/review?people=1`).

### Added: Claude in GitHub (repository tooling, nothing changes in the app)
- `@claude` in issues and pull requests (`.github/workflows/claude.yml`), for the owner and collaborators.
- Automatic review of pull requests from a branch of this repository (`.github/workflows/claude-review.yml`): inline
  comments and a summary checked against the privacy rules of `CLAUDE.md`, then an approval once every CI check is green.
  Merging and releasing stay manual; fork pull requests are reviewed only on request (`@claude review`).

### Added: deferred-debit cards counted by purchase date
- An account whose card lines are mostly booked more than 10 days after the purchase, or that shows full statement batches in two
  months, is a deferred-debit account (one late line on an immediate-debit card changes nothing). The spending views (dashboard month card, Categories, averages, budgets and projection, monthly review,
  year review, anomalies' category spikes, kid budgets, transactions list, MCP tools) count its purchases on the purchase date and
  include the purchases the bank has not debited yet (debits in EUR only, never twice once booked). Cash flow, balances, forecast,
  recurring, subscriptions, loans, rental, export and per-transaction alerts keep the booking date.
- The dashboard and Categories show what a usual month had spent by the same day. The dashboard month card also lists each deferred
  card with pending purchases: what it will still debit, the next debit date, its balance and what is left after.
- A month enters the averages once every deferred card has booked the statement that closes it (a card silent for 45 days is ignored).
- A correction on a pending purchase (category, merchant label, memory) follows it when it is booked.
- A pending purchase that one sync no longer lists is dropped as cancelled only when that sync covered its date (a full sync, or
  a purchase on or after the incremental start date) or a later statement batch covers it; otherwise it is kept with its
  corrections.
- Known: the budget rollover only carries spend-ready months, so an envelope can jump on the batch day.
- API: `month_categories` and the categories overview gain `usual_to_date`, `pending`, `day`, `run_so_far` and `deferred[]`;
  transaction items gain `purchase_date`, `booked_date` and `pending`; the list takes `date_basis` (a cash-flow month opens it by booking
  date) and its totals say what is not debited yet.
- MCP: the spending tools state in a `dates` note that spending uses the purchase date and includes card purchases not yet
  debited; `transactions_search` and `explain_transaction` both give `date` = purchase date, `purchase_date` and `booked_date`.

### Fixed: upcoming payments that will not come
- A series of only two payments (quarterly or yearly) is dropped once its third payment is missed (the last one is older than the
  cadence's maximum gap): two payments three months apart are no longer projected for months after the rhythm broke.
- A confirmed `cancelled` / `switched` decision stops the series in the calendar and the forecast after its effective date, unless the
  bank data contradicts it (a payment after the date): the series keeps being projected and the "still charged" reminder shows.
- Deferred-debit cards: the rhythm of a series is tested on the purchase date written in the description ('FACT ddmmyy'), not on
  the monthly debit day every purchase is booked on; a shop visited about once a month is no longer a "monthly payment". A real
  subscription on such a card stays detected and is still projected on the debit day.
- `coach recurring dismiss ID [--note]` marks a detected series as not recurring (one-off purchases that line up); every detection drops
  it. `coach recurring undismiss ID` undoes it. Stored in `recurring_dismissals` (migration 0027).

### Added: optional LLM usage log line
- With `COACH_USAGE_LOG=1`, each recorded model call also writes one JSON line on stderr (model, job, tokens, cost, duration; never a
  prompt or an answer), so a log collector on the same machine can chart it. Off by default, and the app makes no new network call.

### Changed: prompt caching (cheaper LLM runs)
- The coach on `anthropic-api` caches the conversation too (top-level automatic caching): each turn of the tool loop reads the earlier turns
  and their tool results from the cache instead of paying for them again.
- `openai-compatible` on OpenRouter marks the system message for caching (Anthropic and Qwen models cache only what is marked; OpenAI,
  DeepSeek, Grok and Gemini cache on their own); an `anthropic/` coach model also gets top-level automatic caching, and each coach run sends
  a random `session_id` so the loop stays on the provider that holds its cache. Other hosts get a plain system message.

### Fixed: LLM cost accounting
- Cache writes reported by OpenRouter are logged (they were always 0).
- Cache reads are priced per model (Claude Opus 5.5 0.05x, Claude Fable 5.1 0.025x the input price, 0.1x elsewhere); `claude-haiku-5-5`
  has a price (its cost was logged as unknown). The default model is unchanged.

### Fixed: a monthly salary whose amount varies is part of the forecast (#123)
- A salary with commissions was dropped when its end-of-month dates drifted (up to 38 days apart) or its amounts spread too far, so the
  forecast had no income and `low_balance` alerts fired constantly. It is now a monthly income, projected at the lower quartile of its last
  12 payments (range: the smallest to the largest). On by default for `income.salary`; `recurring_variable_income_categories = []` turns it off.

### Added: loans with a balloon payment (#121)
- `balloon_amount` on a car or consumer loan is the whole last instalment, without insurance. The schedule, net worth, forecast, calendar,
  payment checks, `coach loans` and the web app take it into account, with a reminder before it is due. Prepaying or renegotiating such a
  loan is not modelled, and the app says so.

### Changed: the hygiene check accepts the page counter's host
- `coach dev hygiene` no longer reports the host of the documentation site's page counter in `docs/assets/hit.js`: public on purpose, in that
  file only. The comment of that file no longer links to a repository visitors cannot open.

### Added: import a PDF statement, from the terminal or the web app
- `coach import` reads PDF statements: ABN AMRO, Commerzbank and Crédit Agricole layouts, plus a generic one for lines with a date, a description and an
  amount. When a statement gives its balances they are checked against its transactions; `--force` imports it despite a mismatch.
- The Connections page has an import dialog for PDF, CSV, OFX, QFX and CAMT.053 files: a preview shows the new, duplicate and skipped rows before anything is
  saved, into an existing account or a new manual one.

### Added: PayPal payments, counted once
- A PayPal payment shows its real merchant or counterparty, and transfers between people are told apart from purchases.
- The bank debit that funds a PayPal purchase is matched to it, so the purchase no longer counts twice.

### Added: contracts, documents and running costs of an asset
- A contract, or a single transaction, can be linked to an asset (a car, a home), and the total cost of ownership of an asset adds them up.
- `documents` of a loan or contract accept a link to a cloud file (Google Drive, OneDrive, Dropbox) as well as a local file.

### Added: categories from the web app
- The Categories page can create a category. `housing.home_services` and `housing.supplies` are now part of the packaged taxonomy, in the three languages.

### Added: the `antigravity` backend
- `[llm]` and `[coach]` accept `backend = "antigravity"` (Google's `agy` command). Off unless you choose it.

### Added: finish a bank login on another device
- With the optional `[enable_banking] remote_redirect_url`, a bank connection started on a phone through the app's https address ends in the app instead of on
  `localhost`. `coach security audit` warns when it is set.

### Changed: transactions and dashboard
- "Hide internal transfers" is on by default and hides only transfers between your own accounts: money sent to or received from people stays in the list and the CSV.
- "Spent" uses the cash flow's definition (net of refunds, without transfers, income or savings), and a "By category" panel breaks the filtered list down.
- The cash-flow card shows 6 months, 12 months, 2 years or everything; a click on a month opens its transactions.

### Fixed: loans, connections, review and cards
- Leases and finished loans no longer ask for an outstanding capital or a rate, and finished loans are left out of the monthly payments. Payments that go on
  after the end date are reported by the memory check.
- A bank login that shares no account says so, and no longer blocks the next attempt.
- The review queue leaves out payments already fixed one by one.
- The decision form of a subscription opens on the recorded decision.
- Card attribution reads cards printed as their first six digits and the last one.

### Changed: dependencies, CI and documentation site
- Python and web dependencies updated, `es-toolkit` and `cryptography` included. CI builds and starts both Docker images with the hardening of the compose file.
- The documentation site counts page views without cookies or identifiers; the app itself is not concerned.

## [1.0.1] - 2026-10-18

The `v1.0.0` tag exists, but its release job failed and published nothing: 1.0.1 is the first published release.

### Fixed: the release job
- The scan of a built sdist / wheel reads a member as text only when it is UTF-8 (like a file of the tree): the documentation videos
  (`docs/assets/video/*.mp4`) no longer give false e-mail hits, which stopped the 1.0.0 release job.

## [1.0.0] - 2026-10-18

### Fixed: the release check
- `coach dev release-check` no longer scans another checkout below the root (a git worktree such as `.claude/worktrees/<name>`, a nested
  clone, a submodule): any folder with its own `.git` is skipped, and `.claude/worktrees/` is git-ignored.
- `coach dev hygiene --build-terms` leaves out a login name that is the repository owner of the project URLs (public by the owner's
  decision): it flagged every repository URL, CODEOWNERS and the LICENSE.
- The real-data rule no longer reads a number inside an identifier as an amount (a colour `#0e1743`, a slug `housing-6170`).
- Test fixtures and docs use invented names only.

### Changed: Python 3.14 and pnpm 11
- Python **3.14** everywhere: `.python-version` (so `uv sync`), the CI test matrix, the docs build and the classifiers, matching the Docker
  image. `requires-python` stays `>=3.11`. Every compiled dependency in `uv.lock` (sqlcipher3-wheels, cryptography, pydantic-core, cffi, ...)
  has cp314 wheels for macOS arm64 and linux amd64 / arm64. The base images stay on Debian bookworm.
- pnpm **11.28.6** (`packageManager` in `web/package.json`). Same lockfile format; no dependency runs a build script, so no `allowBuilds`
  is needed. The pnpm 11 supply-chain defaults are kept: a release must be a day old (`minimumReleaseAge`) and sub-dependencies cannot
  come from git or a URL (`blockExoticSubdeps`).

### Fixed: the Docker image builds again on Node 26
- Node 25+ no longer bundles corepack, so the web stage failed at `corepack enable` after the Node 26 bump. The image installs a pinned
  corepack from npm first; pnpm still comes from `web/package.json` (`packageManager`).
- CI builds the image (default and `WITH_CLAUDE_CODE=1`), starts it and waits for its healthcheck, so a base-image bump that breaks the build
  fails its pull request. CI and the release workflow run the same Node major as the Dockerfile (a test checks it).

### Security: dependency upgrades and tighter version floors
- **pypdf 6.20.1**: limits the decoding work per stream and refuses cyclic page trees (contract PDFs are user-supplied).
- anthropic 1.13.0, pydantic 2.14.1, fastapi 0.143.0 (OpenTelemetry auto-setup is now opt-in; the coach does not use it), ruff 0.17.0;
  web: vite 8.3.4, lucide-react 1.55.0, react-query, i18next, react-i18next and @types/node patches.
- The minimum versions in `pyproject.toml` are the tested ones (`mcp>=2.3`, `webauthn>=3.0`, `cryptography>=50`, `uvicorn>=0.54`, ...), so
  a `pip install` of the wheel can no longer resolve an older, untested major.
- pnpm is pinned once, in `web/package.json` (`packageManager`): CI, the release workflow and the Docker image (corepack) use the same version.

### Added: rename, delete and a holder picker in the asset form
- An asset can be **renamed** (a new id) from its form: the loans and goals whose `asset` points to it are updated in the same recorded
  change, previewed first. A rental property is not renamed (its id is the `property-<id>` tag of its transactions).
- An asset can be **deleted** from its form, after a preview; refused while a loan or a goal still points to it.
- **Holder** (assets, loans, contracts) is picked among the household members or Joint instead of typed, so a typo no longer becomes an
  owner nobody is. A `holders` list is replaced by the one holder chosen. A value that is not a member stays visible.
- The asset form shows **Name shown** (the `description`, displayed instead of the id) first, and adds **Employer** (employee savings plan,
  pension) and **Opened on**.

### Changed: the category picker is searchable
- Choosing a category meant scrolling a native list of about a hundred entries. The picker is now a search box (ARIA 1.2 combobox): typing
  narrows the list on the category, its group, its id and its description, ignoring case and accents ("sante", "insur"); arrows, Enter and
  Escape work, and an empty box still lists every category by group. Used by the transaction panel, Review, Gold set, Budgets and the
  category filter.
- Docs: the user guides now say how to tell apart several payments to one merchant (memory annotations on the amount or the bank text,
  `docs/guide/transactions.md`) and point to the opt-in web lookup of unknown shops (`classify enrich`, `docs/guide/categories.md`).

### Changed: the two category queues (merchants to review, transactions to label) share one row layout
- Each page built its rows on its own: the picker and buttons sat on the right of a short row and dropped below a long one, so the cards of
  one list did not line up. Both now use `DecisionRow`: name and badge, one line of facts, then the picker (same width) and its buttons on
  their own line. The transaction queue's source badge moved next to the description, like the reason badge of the merchant queue.
- The merchant queue shows one primary button, like the transaction queue: "Keep <category>" while the picker shows the current label
  (never for a label guessed from a similar merchant), "Set" once another category is picked.

### Fixed: the Insights page renders the coach's Markdown, and its filter shows what it filters
- The coach's write-ups (the weekly summary) showed raw `#` / `##` headings and `*italic*` markers: the web renderer only knew paragraphs,
  `- ` lists and `**bold**`. It now reads the text line by line: headings, bullet and numbered lists (also right under a heading, without a
  blank line), `*italic*`, `**bold**` and `` `code` `` (never `_italic_`: category keys hold underscores), still as React nodes, never HTML.
- Choosing a kind on Insights only filtered the cards below the coach's write-ups, which stayed on top, so the tabs seemed to do nothing. The
  coach's write-ups have no kind: they now show under "All" only.

### Fixed: SSO works with an authentik proxy provider (E16)
- authentik signs the `X-authentik-jwt` of a PROXY provider with HS256 and the provider's client secret, always: it clears a proxy provider's
  signing key on every save, so its JWKS is empty and every token was refused (`algorithm`), leaving the login-link page. New
  `[ui] sso_signing = "client_secret"`: the token is verified with the secret `sso_client_secret` (`COACH_SSO_CLIENT_SECRET`, or a Docker secret
  file), HS256 only, no fetch; the app refuses to start without it. `sso_signing = "jwks"` (the default) keeps the RS / ES / PS keys of
  `sso_jwks_url`, and its refusal of an HS token now says which setting to use. Docs: the authentik recipe in `docs/configuration/remote.md`.

### Fixed: the login link no longer lands in the container log behind a proxy (#37)
- In a container without a terminal, `coach ui` writes the one-time login link to the private `login-link.txt` instead of printing it. That only
  happened in the loopback container mode: with `[ui] allow_remote = true` (the Tailscale and authentik recipes) every start printed a valid link
  into `docker compose logs`. The file is now used whenever the process runs in a container with no TTY, whatever the bind mode; the
  "publish the port on 127.0.0.1 only" warning stays specific to the loopback container mode.

### Added: sign in with a passkey, or through your SSO proxy (E16)
- The one-time login link was the only way into a session: fine on the machine, heavy on a phone away from home (a shell on the server for every
  new session). Two opt-in ways in, both off by default, the link still works next to them and remains the enrolment and recovery path.
- **Passkeys** (`[ui] passkeys = true`, migration 0024 `ui_passkeys`): enrolled from a session (Household > Passkeys; a child: My money), a passkey
  (Face ID, Touch ID, Windows Hello, a security key) opens exactly the login it was made for, on the host name it was made on. The server
  (`py_webauthn`) checks origin, relying-party id, signature and counter; challenges are single-use and short-lived; sign-in attempts are rate
  limited; a loopback address is refused as relying party (use `localhost`). Ten passkeys per login, removable one by one; a child manages its own.
- **SSO through an identity-aware proxy** (`[ui] sso = "authentik"` with `sso_jwks_url`, optional `sso_issuer` / `sso_audience`, and a
  `[ui.sso_users]` table): an API call without a session but with authentik's `X-authentik-jwt` is verified against the provider's JWKS fetched from
  the CONFIGURED URL (egress kind `ui.sso`, cached), mapped by `preferred_username` / `email` / `sub` to `"owner"` or a `coach users` login, and the
  ordinary cookie is issued on that response. A plain identity header is never trusted. Refusals say why (`sso_missing`, `sso_unmapped` with the name to
  map, `sso_rejected` with a one-word reason); "Sign out" also ends the proxy's session. Requires `allow_remote`, `remote_tls_ack` and `allowed_hosts`.
- `coach security audit`: `ui_sso` and `ui_passkeys` checks; `coach config show` lists the new keys (identities are counted, never printed).
- Docs: `docs/configuration/remote.md` (both recipes, Traefik labels), the security model in `docs/ui.md`, the threat model and the
  residual risks in `docs/security.md`, the egress inventory in `docs/privacy.md`.

### Changed: the landing page has a real light theme, and the film a voice-over
- The hero, the redaction card, the stats and the privacy section follow the theme (they stayed dark, and "The model sees" turned the card
  white with unreadable text: its state class clashed with the model cards' `.model`). The theme button shows the theme it switches to.
- The film is narrated in English and French (`film.en.mp4`, `film.fr.mp4`, with WebVTT subtitles); the page picks the visitor's language
  and has a switch. `scripts/demo/make_film.py` renders it with Kokoro, an open-weight speech model run locally (or `--tts edge`).

### Security and privacy: findings of the pre-publication review of 2026-10-09
- The classification and document-extraction `claude -p` (`classify run|compare|enrich`, `eval models`, `memory doc extract --send`) now gets the
  same isolation as the coach runtime: no settings file, hooks off, no slash command, every built-in tool denied (`WebSearch` only for `enrich`),
  `--restricted` when configured, and an empty temporary working directory. Before, the project's `CLAUDE.md`, the user's own `CLAUDE.md`, the
  auto-memory and any hook of the current directory could be added to a classification prompt (regression test in `test_llm_backends.py`).
- `coverage` (the first call of every coach run) sent the real bank names, even in coarse mode. The redactor now maps a `bank` field to its kind
  (`regional bank`, `online bank`) in coarse mode and strips the region in standard mode, like the memory context already did.
- The classification payload no longer carries the known towns (cut from the descriptor, the raw example and the kNN hints, as `enrich` already
  did) nor the exact average amount per merchant: it is rounded to an order of magnitude (1-2-5 series). `docs/privacy.md` now lists every field.
- Web app: a stray `?dry_run=true` on an endpoint that has no dry run no longer skips the audit row nor opens the lax preview budget; the
  middleware checks that the matched endpoint really takes `dry_run` (`DRY_RUN_TABLE`). Remote mode sends `Strict-Transport-Security`. A missing
  secret is reported by name only (never the path of the secrets folder).
- `.dockerignore` mirrors `.gitignore` for every personal file pattern; the image carries OCI source / licence labels; the Claude Code permission
  template denies `Write` on `memory/` and `coach-home/` and reading the Docker secrets folder.

### Documentation
- `docs/enable-banking.md`: who Enable Banking is (a Finnish FSA-registered AISP), what it sees and keeps, its free personal-use terms, what was
  not found (no published certification), and the exact read-only calls this app makes, with dated sources.
- README: a "personal open-source project, no warranty, not a regulated service" paragraph under the disclaimer. `docs/privacy.md`: an
  "Other people's data" section for the other adults, the children and the counterparties. `docs/security.md`: the key location and the 180-day
  consent corrected, log rotation, the `[coach] claude_env` caveat.
- `LICENSE.choose.md` (the decision aid, which still said "not licensed yet") is removed: the licence is MIT, in `LICENSE`.

### Fixed: "Ask the coach" went blank after a question in recent browsers
- Recent Chromium returns a Promise from `scrollIntoView`; the page's auto-scroll effect returned it to React, which called it as a cleanup function and
  unmounted the whole app on the next answer. The effect now has a block body (regression test in `Coach.test.tsx`).

### Added: documentation site and demo household
- A public site (GitHub Pages, `.github/workflows/docs.yml`): a landing page (`website/`) and a MkDocs Material documentation under `/docs/` with a
  getting-started path (demo, install, quickstart, banks, running on a server), a user guide of every page with light / dark / phone screenshots,
  the configuration (models, privacy modes, alerts, daily job, remote access), Claude Code and its skills; the existing technical docs are its reference.
  Build: `bash scripts/build-site.sh` (strict).
- `scripts/demo/`: a fully SYNTHETIC demo household (`seed_demo.py`: the Rossi family, 24 months on invented banks and merchants, loans, a lease, a rental
  flat, subscriptions, budgets, goals, questions, proposals, alerts, insights, a child login) in a scratch home that never touches the Keychain; `run_demo.sh`
  starts the web app on it with a scripted `claude` that makes real tool calls and fills a pre-written answer with the figures they return (no model, no
  network); `shoot.py` and `make_film.py` produce the screenshots, screencasts and film of the site.

### Fixed: a bank entry that is not booked no longer breaks the app
- The sync stores only `BOOK` entries (or entries without a status) as transactions; any other status (`PDNG`, `OTHR`, `HOLD`...) goes to the pending list.
  A booked entry without a booking date takes its value or transaction date; one with no date at all is pending. Before, an `OTHR` entry without a date
  was stored with an empty date and every page failed to load.
- Migration 0023 repairs a database that already holds such rows (moved to the pending list; a pre-migrate safety copy is taken first).

### Added: the `claude-code` backend in Docker
- Opt-in: `--build-arg WITH_CLAUDE_CODE=1` adds the self-contained Claude Code CLI at a pinned version, checked against a pinned integrity hash (no Node at runtime);
  on a Linux host the host's own native `claude` binary can be bind-mounted on `/opt/claude/bin/claude` instead. The default image is unchanged.
- New optional secret `claude_code_oauth_token` (`claude setup-token`), passed to `claude` as `CLAUDE_CODE_OAUTH_TOKEN` by the coach and by classification.
  The finance MCP server started by `claude` now receives the secret-store LOCATIONS (`COACH_SECRETS_BACKEND`, `COACH_SECRETS_DIR` ...), so it opens the
  database in a container. `coach doctor` checks the CLI and the token in a container; `coach security audit` lists the token. See `docs/docker.md`.

### Added: OpenAI-compatible model providers (OpenRouter, Eden AI, vLLM ...)
- A fourth LLM backend, `openai-compatible`, for AI categorization (`[llm] backend`) and the coach (`[coach] backend`): any OpenAI-style `/chat/completions` API.
  Settings `[llm] openai_base_url` (default `https://openrouter.ai/api/v1`; https, or http on this machine only), `[llm] openai_model` (the provider's model id) and the secret
  `openai_api_key` (environment `COACH_OPENAI_API_KEY`, deliberately not `OPENAI_API_KEY`). The coach needs a model with tool calling and refuses clearly otherwise.
- Its own egress flow `llm.openai-compatible` (refused under `[privacy] local_only`), `coach doctor` and `coach security audit` checks for the key. On OpenRouter the requests ask
  for providers that do not store or train on prompts (`[llm] openrouter_deny_data_collection`, on by default). The cost is logged only when the provider reports it.

### Security
- The classification backend `claude-code` (`claude -p` for labelling and `classify enrich`) no longer inherits the whole process environment: it gets the
  same minimal environment as the coach runtime (`PATH`, `HOME`, `USER`, `LANG`, `LC_*` ... plus the names listed in `[coach] claude_env`), so `COACH_DB_KEY`, `COACH_BACKUP_KEY`,
  `COACH_PROPOSAL_KEY`, `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` are never passed to it. The allowlist moved to `coach.claude_cli`, shared by both.

### Fixed: hygiene scan inside a git worktree
- `publishable_files` never lists a path named `.git` (file or folder, any depth): in a worktree or a submodule `.git` is a file holding an absolute
  `gitdir:` path, which made `tests/test_hygiene.py` and the release check's personal data scan fail there.

### Added: multi-language web app, part 4h (see `docs/i18n.md`, "Server text")
- Household, Kids' money and Who pays notes, the Set up checklist and first-run wizard, the Connections health problems and sync results, the calendar titles and the
  generated memory questions are shown in the interface language. Generated questions store optional `topic_code` / `question_msg` / `context_msg` in
  `open-questions.yaml` (older files load unchanged; questions proposed by the coach stay plain text). The `.ics` export, the MCP tools and the CLI keep the English.

### Added: multi-language web app, part 4i (see `docs/i18n.md`, "Server text")
- The memory check (Memory > Check), the warnings of a memory write preview and the invalid budget entries are shown in the interface language (`memoryCheck.*`, `memoryLoad.*`);
  `coach ...` commands, file names and ids stay as they are, Pydantic's own text is passed through. `coach memory check` and the MCP tools are unchanged.

### Added: multi-language web app, part 4g (see `docs/i18n.md`, "Server text")
- The rental property page shows the missing facts, the scheme warnings, the tax-year candidates (items, bounds, sources, unknowns, documents), the reduction notes,
  the loan-rate, market and equity readings, the signals and the scenarios in the interface language. Scheme names stay as proper nouns; the general-advice, tax and
  loan disclaimers come from `disclaimers.py` in the same language. New param type `*_num` (a plain decimal in the reader's number format). MCP and CLI unchanged.

### Added: multi-language web app, part 4f (see `docs/i18n.md`, "Server text")
- Loans and net worth: the unknown values and their reasons, the missing loan fields, the schedule hints and assumptions, the scenarios (early repayment, renegotiation,
  insurance: notes, penalty explanations, options, verdicts), the fields inferred from the payments and the lease checks are shown in the interface language.
  Legal citations stay as written; the loan disclaimer comes from `disclaimers.py`. The MCP tools and the CLI keep the English.

### Added: multi-language web app, part 4d (see `docs/i18n.md`, "Server text")
- The transaction panel shows why a transaction has its category (the steps of the decision chain and their details), why an annotation or an attribution rule does not match,
  and the warnings of a category change in the interface language. `coach explain` and the MCP `explain_transaction` output are byte-identical to before.

### Added: multi-language web app, part 4c (see `docs/i18n.md`, "Server text")
- Insight cards (anomalies, price changes, forecast, budgets, subscription reminders, loan and rental alerts) and alert events (bank consent, failing sync, kid budgets, AI usage)
  carry `title_msg` / `body_msg` and are shown in the interface language on Insights, the Dashboard, Alerts and the loan pages. New rows store the codes in the existing
  `anomalies.payload` and `alert_events.payload` (no migration); older rows keep their English. Messages sent outside the machine (ntfy, e-mail, Telegram) and the CLI are unchanged.
- New short disclaimer `tax_short` in `disclaimers.py` (the English is the text the rental scheme card already showed).

### Added: multi-language web app, part 4e (see `docs/i18n.md`, "Server text")
- The subscription inventory shows the cancellation rules (name, summary, method, conditions, missing facts), decision checks, usage, offer notes and contract-draft warnings
  in the interface language; the legal citations stay as written, and the contract disclaimers come from `disclaimers.py` in the same language (`GET /meta/disclaimers`).
  The MCP tools, the CLI, letters and the calendar keep the English (`cancellability(..., messages=False)` by default).

### Added: multi-language web app, part 4b (see `docs/i18n.md`, "Server text")
- The coverage notes of the analytics results (incomplete months, non-EUR transactions left out, low confidence of a category, partial year, ...) carry `notes_msg` next to `notes`
  and are shown in the interface language on the Dashboard, Categories, a category's page and Subscriptions. The MCP finance tools and the CLI `--json` output never contain a `*_msg` key.

### Added: multi-language web app, part 4a (see `docs/i18n.md`, "Server text")
- Server text the web translates: next to an English sentence the API can send `<field>_msg` = `{code, params, text}` (built by `coach.i18n_msg.server_msg`, raw params typed by their name:
  `*_date`, `*_month`, `*_amount`, `*_pct`, `*_category`, `*_group`, `count`); the web renders it with `tServer()` (new namespace `server`) and falls back to the English text. The CLI, the MCP finance tools and the stored rows keep the English.
  First use: the balances note of the Dashboard.
- Fixed vocabularies sent as codes are named in the interface language: alert kinds, subscription groups, balance types, the first-run wizard steps, the onboarding steps, account purposes, the household line of the forecast,
  and the kinds of assets, loans and contracts in Memory and Wealth.
- Category and group names are translated by id (new namespace `taxonomy`, every group and leaf of the built-in taxonomy); a custom leaf keeps its title-cased id. A few English names changed too ("Electricity and gas", "Online marketplaces", ...).
- API errors are shown in the interface language for the generic codes (session, CSRF, rate limit, not found, validation, migration pending...); a domain rule keeps the server's own message.
- `GET /meta/disclaimers?lang=` returns the AI-generated label in one language (its wording still lives only in `src/coach/disclaimers.py`); the web no longer copies it, and a coach insight carries `ai_label_short`.
- The forecast flag "N account(s) without balance left out" is now the code `accounts_without_balance:N` (the MCP `forecast` / `what_if` output shows the code; the insight id of a household forecast card changes once).

### Added: multi-language web app, part 3 of 5 (see `docs/i18n.md`)
- Translated into French and Italian: the pages Alerts, Loans & net worth, Rental property, Memory, Set up, Connections, Household, Who pays what, Kids' money, the child's home page, Gold set and AI usage
  (namespaces `alerts`, `wealth`, `rental`, `memory`, `setup`, `connections`, `household`, `kids`, `quality`). Text sent by the server, the `coach ...` commands and the legal terms of a rental scheme stay as they are.

### Added: multi-language web app, part 2 of 5 (see `docs/i18n.md`)
- The pages Dashboard, Transactions, Categories (with a category's page and Merchants to review), Budgets, Subscriptions & contracts (with the inventory), Calendar, Insights, Ask the coach and "page not found"
  are translated into French and Italian: one namespace per page area (`dashboard`, `transactions`, `categories`, `budgets`, `subscriptions`, `calendar`, `insights`, `coach`). Text sent by the server is still in English (step 4).

### Added: multi-language web app, part 1 of 5 (see `docs/i18n.md`)
- The web app has one **language** setting (English, French, Italian) in the header and the "More" sheet; it replaces the "dates and numbers" selector and sets the interface text, the date / number / money format (`en-GB`, `fr-FR`, `it-IT`) and `<html lang>`.
  The choice is saved in the browser (the former `coach.locale` value is migrated); by default the first supported language of the browser is used, else English.
- `i18next` and `react-i18next`, bundled JSON files under `web/src/locales/<language>/<namespace>.json`, typed keys, a single language registry (`web/src/i18n/languages.ts`): adding a language is a folder of JSON files and one entry.
  A completeness test fails when a translation misses a key, a plural form or a `{{variable}}`.
- Translated in this step: the navigation, the header, the sign-in page and the shared components (dialogs, charts, transaction panel, loan dialog, item forms). The pages follow in steps 2 and 3, the text sent by the server in step 4.

### Changed: release hygiene and hardening (security scan of 2026-10-06)
- The project is licensed under MIT (`LICENSE`); the security contact is GitHub's private vulnerability reporting; the repository URL is set in `pyproject.toml`.
- CI actions are pinned to commit SHAs, Dependabot watches uv, pnpm, GitHub Actions and Docker; the Docker base images are pinned by digest.
- The CAMT.053 import parses with `defusedxml` (DTD, entities and external references refused) in addition to the existing pre-check.
- An unexpected API error no longer names the exception type in the response body.

### Added: rental property under a tax-incentive scheme (E15, see `docs/rental.md`)
- A rental property is an asset of kind `real_estate_rental` with its `account`, `loan`, `scheme` (a name: data), a `commitment` block (start, length, end, rent cap, tenant income limit, reduction rate, extension decision), a typed `market_rate`
  and declared `vacancies`: every figure is the owner's own, nothing is looked up and a missing fact is listed and asked (one open question per property, `memory check` on the links).
- Property flows: three new taxonomy leaves (`housing.property_tax`, `housing.property_management`, `housing.property_insurance`) and generic French rules (taxe fonciere, gestion locative, PNO / GLI, copropriete, an incoming loyer); an older copy gets
  them with `coach taxonomy merge-package`.
- `coach rental list / show / cashflow / pnl / scheme / tax / indicators / flows` and the writes `add / edit / extension / vacancy / market-rate` (previewed, typed yes); the Rental page (`/rental`) and `GET /rental/...`: the monthly cash flow with the effort d'epargne and the
  vacancy months, the yearly P&L (loan interest and principal from the E9 schedule), the commitment with its reminders, the tax-year candidates of the rental-income return (micro-foncier vs reel, the scheme reduction from the declared price and rate, a documents checklist),
  and the renegotiate-or-sell indicators (loan rate vs the market rate typed, end of the commitment, net equity).
- Alert kinds `scheme_end`, `scheme_check`, `rent_missing` (local content, minimal external messages); a `rental` card kind in the Insights feed.
- New MCP tool `rental_overview` (read-only; a property is `asset-N`, never an address, manager, lender or tenant); `tax_candidates` gains `fr-revenus-fonciers` and computes the Pinel reduction from the declared price and rate.
- `[analytics]` settings `rental_reminder_months`, `rental_rent_grace_days`, `rental_rate_gap_pts`. No migration.

### Added: household and people (E14, see `docs/household.md`)
- Members and owners: the Household page (members, account owner and purpose editing, attribution rules, logins, audit); `coach accounts set` stores the member id and refuses an owner that is neither
  `joint` nor a declared member.
- Attribution: every transaction belongs to a person (`member id | joint | nobody`): a manual reassignment (`coach household assign / unassign / why / log / undo`, the transaction panel; recorded
  in `tx_person_log`, reversible), then `attribution` rules in `household.yaml` (account, card last four digits, merchant / description pattern, direction, amount), then the owner of the account.
  `coach explain` and the panel say why.
- Person views: `?member=` on every analytics endpoint, the person switch in the header, a `member` pseudonym argument on the analytics MCP tools (a member view of the dataset: their
  transactions on any account, the balances of the accounts they own).
- The children's money (`coach household kids`, the Kids' money page, the `kids_money` tool): regular pocket money detected or declared, extra top-ups with their source, spending, month-end
  balance trend, pocket versus extra. Kid budgets (`coach household budget`) with a gentle, LOCAL-ONLY `kid_budget` alert kind.
- Transfers across the household's banks: `[transfers] cross_bank_window_days` (default 5) and household members named in a leg as strong evidence; a parent's top-up stays an internal transfer for the
  household and is the child's income in the children's view.
- Who pays what (`coach household allocation / allocate`, the Who pays what page, the `who_pays` tool): shared costs split equally, by income or by custom percentages; the settlement adds up to zero.
- Per-person logins (`coach users add / list / set-role / disable / enable / remove / prefs / audit`, `coach ui --login-link --user ID`): adult = all data, child = own data through `/api/v1/me/*` only,
  enforced server-side on every endpoint, deny by default; per-login preferences; an audit log of web changes and `Source: ui:<login>` in the memory history. The one-time link, CSRF, Host checks, CSP and
  the terminal-only acceptance of memory proposals are unchanged.
- Cross-bank transfer matching runs in two passes (the original window first, pairs locked; then a wider, strong-evidence-only pass on the leftovers): it can only add links. A model gets an age band, never a birth year.
- New MCP tools `household_overview`, `kids_money`, `who_pays`; migration 0022 (additive: `tx_person`, `tx_person_log`, `ui_users`, `audit_log`).

### Changed
- `LoginTokens.issue(user=...)`, `Security.new_cookie(user=...)` and `parse_session` carry a login in the one-time token and the signed cookie; `coach.api.state.UiMemoryStore` derives the history
  source from the login of the current request.

## [0.2.0] - 2026-10-06

First packaged release: everything of epics E0 to E12, installable in ten minutes, and ready to publish once the owner chooses a licence.

### Added: packaging and first run (E13)
- `coach init`: a fresh private home in one command (commented `config.toml`, 0700 data folder, memory skeleton of templates only, secrets generated after a typed
  confirmation, empty encrypted database). Idempotent, never overwrites, `--dry-run`.
- `coach doctor`: Python, SQLCipher, secret store and secrets, database, Enable Banking, permissions, built web app, `claude` command, git; every problem comes
  with its next step; `--json`.
- `coach setup`: the resumable first-run wizard (init, Enable Banking, first bank, first sync, categorize with a printed dry run and an explicit privacy choice,
  onboarding interview, optional daily job). Nothing leaves the machine without a typed word at the step that sends it. The web Setup page shows the same steps read-only.
- `coach setup enablebanking`: guided creation of your own Enable Banking application in restricted mode, with key handling and an optional `coach check`.
- Docker: multi-stage `Dockerfile`, `docker-compose.yml` (non-root, read-only root filesystem, dropped capabilities, port on 127.0.0.1 only, docker secrets),
  `file` secrets backend (`COACH_SECRETS_BACKEND=file`), `coach schedule loop` for the daily job without launchd, container defaults. Statically checked in the tests; not built by them.
- Package metadata, classifiers, the built web app, migrations, data files and the shipped templates in the wheel; `uvx` / `uv tool` / `pipx` install paths.

### Added: open-source readiness (E13-4)
- README for newcomers, CONTRIBUTING (parsers, skills, review checklist), SECURITY, CODE_OF_CONDUCT, `docs/architecture.md`, `docs/reference.md` (the former README),
  `docs/docker.md`, `docs/release.md`, `LICENSE.choose.md`, a Claude Code permission-rules template (`docs/claude-settings.example.json`).
- `coach dev hygiene` and `coach dev release-check`. The scan covers every publishable file (everything `.gitignore` does not exclude) and the sdist member list, with structural rules
  (keys, home-folder paths, valid IBANs, e-mail addresses) and a real-data rule driven by a LOCAL term file (`hygiene-terms.txt`, never in the tree: `coach dev hygiene --build-terms`
  derives it from your database and memory). No hash, salt or list of real terms ships with the package. A missing local file FAILS the release check; `--ci` skips only that rule and says so.
- GitHub Actions workflow (pytest, vitest, type check, lint, release-check).

### Changed
- `.gitignore` reviewed: the built web app (`src/coach/api/static/`) is not committed and is built by CI, Docker and the release procedure; `.claude/settings.json`,
  `config/taxonomy.yaml`, `config/rules.yaml`, `secrets/` and `coach-home/` are ignored.
- The market research moved from `reports/` and `research_notes/` to `docs/research/` (it contains no personal data).
- Test data, docs and examples were re-invented where they echoed real-looking names, places, merchants, amounts and the household's situation; built-in name lists are generic.
- `coach config set-secret`, `wipe` and the scheduler preflight work on the active secret store.
- The web app may listen on all interfaces only inside a real container (marker file or cgroup) AND with `[ui] container_bind = true` (written by the image's `coach init` only); it warns at start
  that the port must be published on `127.0.0.1`, and does not print the login link into the container logs. The compose file publishes on the host's loopback only; a lint rule rejects any example that does not.
- Connecting a bank from the Docker image: the HTTPS redirect server listens on 0.0.0.0 inside a real container only (marker AND `[callback] container_bind`, written by the
  image's init), published as `-p 127.0.0.1:8443:8443`; hints name `docker compose run --rm coach ...`; `coach finish` tolerates a shell-escaped or quoted paste and never echoes the code.
- The `file` secrets backend checks the folder (owner, 0700) and writes with a random temporary name, `O_EXCL | O_NOFOLLOW`, 0600, fsync, atomic rename.
- The sdist excludes `docs/research` and `evals`.

### Known limits
- No licence yet (owner's decision): the release check fails until `LICENSE` exists.
- The Docker image has not been built or run by the automated checks; the Enable Banking guide has not been run against the live control panel.

## Earlier work (summarised by epic; this project had no public releases before 0.2.0)

- **E0 Foundations**: single `coach` package and CLI, `config.toml` + secrets in the Keychain or environment, numbered migrations, SQLCipher encryption, launchd scheduler, encrypted backups.
- **E1 Bank ingestion**: Enable Banking connect / finish flow with a local HTTPS callback, longest history at first link, deduplication, pending transactions, balances, PSD2 call limits,
  consent tracking and renewal, connector health, CSV / OFX / QFX / CAMT.053 imports, internal transfer matching.
- **E2 Normalization and categorization**: per-bank description parsers, a two-level taxonomy, rules, household memory annotations, a local nearest-neighbour step, canonical merchants, split transactions,
  LLM labelling with redaction, batches and a review queue, corrections as permanent memory.
- **E3 Household memory**: plain-file memory (Markdown + YAML) with schemas, validated and recorded writes (local change history), proposals the user accepts, open questions, documents, explain and context for models.
- **E4 Analytics**: coverage-aware averages, recurring payments and price changes, anomalies, cash-flow forecast, budgets, goals, calendar, year in review.
- **E5 Web app**: local React app (dashboard, transactions, categories, budgets, subscriptions, loans, calendar, insights, memory, connections) behind a one-time login link, loopback only.
- **E6 Coach runtime**: finance MCP server (redacted read-only tools, injection guard), coach backends (Claude Code, Anthropic API, Ollama), "Ask the coach", digests, insights.
- **E7 Skills**: monthly review, explain a spike, subscription audit, contract check, find cheaper, mortgage check, what-if, tax helper, onboarding interview.
- **E8 Subscriptions and contracts**: inventory, usage questions, cancellability rules (FR / IT), alternatives with sources, letters, decisions and savings tracking.
- **E9 Loans, mortgage and net worth**: schedules, payment alerts, inference from bank data, net-worth history, scenarios, end-of-lease reminders.
- **E10 Alerts**: signals to events, noise control, the weekly summary, in-app centre, optional macOS / ntfy / e-mail / Telegram channels (all off by default, minimal messages).
- **E11 Privacy, security and compliance**: egress policy and journal, `local_only` / `offline` modes, security audit, export and wipe, AI-generated labels and disclaimers, the agent threat model.
- **E12 Quality**: parser fixtures synthesised without real data, gold set and evaluations, model comparison, usage and cost tracking, structured run logs.

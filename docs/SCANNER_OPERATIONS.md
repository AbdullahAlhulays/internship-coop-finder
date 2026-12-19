# Scanner investigation

Evidence: [failed run 46933496984](https://github.com/AbdullahAlhulays/internship-coop-finder/actions/runs/46933496984), December 2, 2026, commit 9b06573a864e047e438904610145642ce2a45edb. This historical run predates the latest main branch; do not assume all subsequent behavior is identical.

## Findings

- Groq returned HTTP 429 repeatedly; extraction exhausted its three attempts for a post.
- A later HTTP 400 carried code json_validate_failed and reported completion truncation before valid JSON. The current generic non-success branch classifies HTTP 400 as non-retryable. The runner treats non-retryable ModelError as provider_blocked and skips remaining channels. This output-generation failure is therefore conflated with an authentication/model configuration failure.
- The run delivered ten queued Telegram cards successfully. A final extraction-failure reporting step returned exit 1. This was partial progress with unresolved extraction failures, not proof that the Telegram bot was broken.

## Proposed remediation

Classify the explicit json_validate_failed code separately from credential failures; retain bounded retries and sanitized errors. Review input size and output budget against observed provider limits. Do not simply increase attempts, raise spending limits, mark failed posts seen, or remove the failing status. Add a shared provider budget/circuit breaker for recurring 429s before tuning scan volume. Preserve durable pending state and receipts.

Local proposal: classify only this recognized generation code as retryable, without logging the provider body. This is a narrow patch, not a complete rate-limit remedy. Provider-budget tuning and a controlled live validation remain separate operational decisions.

## Safe verification

Use mocked provider responses to cover 429, credential errors, JSON-generation errors and malformed successful output. Run existing parser/extraction/state/delivery tests without real secrets. Do not dispatch the production scanner, send Telegram cards, rotate credentials or alter quotas merely to investigate. A live run should be deliberately scheduled after reviewing the local patch and provider account limits.

## Final portfolio recheck — December 6, 2026

The latest inspected failed run is [47638712362](https://github.com/AbdullahAlhulays/internship-coop-finder/actions/runs/47638712362), commit `c0eaf6ae8c3cad397adb575351e87fe78ad93c1b`. Its log again reports HTTP 400 with `json_validate_failed`, classified as a blocked provider. This confirms that the historical classification problem remains relevant; it does not establish that retrying alone would resolve it. The five recent scheduled runs inspected are failures.

All 12 existing Python test scripts passed with credentials removed and socket network access disabled. These cover parsing, extraction/state/delivery and approval/publication logic with mocks, not actual Groq reliability or Telegram delivery. The frontend build and ten CV model tests also passed.

The SEO checker still fails first at `/companies/kapsarc`. A read-only inventory found 31 publishable company slugs without an English sourced overview; this is broader than one missing description. Do not invent company facts, remove assertions or hide failing status to claim a green check. Source and review the missing localized content, then rerun build and SEO validation.

The code and provider settings were not changed during this final presentation review. A bounded error-classification patch, provider-budget review and a deliberately controlled live validation remain separate operational work. No scanner, approval dispatch, provider request, Telegram message or production configuration change was performed by this recheck.

## Remediation — December 19, 2026

Inspected failing scheduled runs through [50453897965](https://github.com/AbdullahAlhulays/internship-coop-finder/actions/runs/50453897965) (`0867aae`) and live channel feeds (`SALTRAI`, `nobthacv1`, `cooptraning_inksa`):

- Every hourly run since December 13/14 aborted in ~5 seconds on the first unseen post (`nobthacv1:2368`, a ~1,900-character multi-track Arabic post).
- On `openai/gpt-oss-20b`, duplicating the full post body into both `description` and `evidence.description` alongside default `reasoning_effort` (`medium`) and no explicit `max_completion_tokens` triggered Groq HTTP 400 `json_validate_failed`.
- Because `agent/extract.py` marked HTTP 400 non-retryable, `agent/run.py` flagged `provider_blocked=true` and aborted the rest of `nobthacv1` (`2369`–`2387`) and skipped `cooptraning_inksa` (`4680`–`4699`) on every run, creating a head-of-line freeze.

Implemented fixes:
- `agent/extract.py`: classify HTTP 400 `json_validate_failed` as a retryable per-post error with sanitized messaging; guard against empty/malformed 200 payloads; parse `Retry-After` text fallback from 429 JSON error bodies; set `max_completion_tokens=4096` and `reasoning_effort="low"` for `openai/gpt-oss-*` models; remove `evidence.description` from `SYSTEM_PROMPT` to stop doubling output tokens on long Arabic posts.
- `agent/run.py` & `.github/workflows/scan-opportunities.yml`: add a consecutive 429 exhaustion circuit breaker (`rate_limited`) so sustained rate limits pause remaining channels while still committing and delivering cards extracted earlier in the run.
- `agent/test_extract.py` & `agent/test_run.py`: added offline test coverage; all 12 Python test suites pass.

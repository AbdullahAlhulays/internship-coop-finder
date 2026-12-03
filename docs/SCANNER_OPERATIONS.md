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

## Checks during portfolio review

Production build and all ten CV model tests passed. The SEO checker failed at /companies/kapsarc because a sourced company overview was missing. This is a separate content-completeness issue; no company facts were fabricated to bypass it. The proposed Python patch is not deployed or tested: a usable Python interpreter was unavailable in this session.


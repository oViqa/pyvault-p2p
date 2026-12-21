---
name: secure-code-review
description: Run before the first external demo and before release. Produces docs/security_review.md with ranked findings.
---
1. Use the security-auditor agent if Hiba agreed to spawn it. Otherwise run its checklist yourself and label the result a same-session self-review.
2. Scope: src/pyvault, tests, the dependency lock, logging, docs/threat_model.md.
3. Run `uv run bandit -r src/pyvault`, `uv run pip-audit` and `uv run ruff check .`, and record their real output.
4. For each finding record severity, file:line, evidence, impact, fix, regression test and residual risk.
5. Fix the critical and high findings, then retest and record the retest.
Never call the result a professional audit.

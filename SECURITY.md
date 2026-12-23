# Security Policy

## Reporting a Vulnerability

Please report suspected security vulnerabilities privately through GitHub
Private Vulnerability Reporting on this repository:

- https://github.com/AutomatestHQ/chaos-cut/security/advisories/new

Do not open public GitHub issues for security vulnerabilities, credential leaks,
unsafe model deserialization (`torch.load` without `weights_only=True`), path
traversal, or CI runner isolation defects.

## Supported Versions

Security fixes are delivered to the active `main` branch (`v4.0.x`).

## Security Invariants Enforced in CI

- All external fork pull requests execute strictly on ephemeral GitHub-hosted
  `ubuntu-latest` runners (never `self-hosted`).
- All tracked files pass `gitleaks` (`secret-scan`) and `test_repo_hygiene`
  checks for credentials and private workstation paths.
- Model loading enforces `weights_only=True`, pinned revisions for
  `trust_remote_code=True`, and the three-axis commercial-safe SPDX allowlist.
- Untrusted Lottie JSON expressions (`runExpressions: true`) are rejected by
  default.

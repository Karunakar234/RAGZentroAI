# Security Policy

## Reporting a vulnerability
Please **do not open a public issue**. Use GitHub's private vulnerability reporting ("Security" tab → "Report a vulnerability") on this repository. We aim to acknowledge within 5 business days.

## Supported versions
Only the latest `0.x` release on `main` receives fixes during pre-release development.

## Security principles
- Deny-by-default APIs; authorization is enforced in code and in the database (row-level security), **never** by an LLM.
- Documents, web pages, emails and tool outputs are **untrusted data**. They can never change system instructions or grant tool permissions.
- Secrets live only in environment variables or a secret manager. They are never committed, logged, or returned in API responses or health details.
- Agents must get explicit human approval before sending messages, modifying external records, deleting data or incurring significant cost.
- Services run as non-root users. Published Docker ports bind to `127.0.0.1` by default.

The current security posture and known gaps are tracked in [SECURITY_REPORT.md](SECURITY_REPORT.md).

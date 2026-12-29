# Security

Fortitude is a paper-trading app. It places no real orders and holds no real money.

## Reporting a problem

Please do not open a public issue for a security problem. Use **Security → Report a vulnerability** on this repository, which sends a private report to the maintainer.

Include what you found, how to reproduce it, and what it could expose.

## What is checked on every pull request

- Secrets scan (gitleaks) on the changed commits.
- Known-vulnerability audit of the Python and JavaScript dependency trees.
- Lint, strict types, guards, schema diff and tests (`make check`, `make test-db`).

Dependabot opens monthly pull requests for outdated actions and packages.

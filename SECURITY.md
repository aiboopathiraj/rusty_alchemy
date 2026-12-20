# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability (for example, SQL injection in the compiler/DDL layer, memory safety bugs in `unsafe` PyO3 FFI code, or credential leaks in URL logging), please **do not** open a public GitHub issue.

Instead:
1. Use GitHub's **Private Vulnerability Reporting** ("Report a vulnerability" under the repository's Security tab), or
2. Contact the maintainers directly via the contact email on the repository profile.

Please include:
- A clear description of the vulnerability and potential impact.
- Minimal reproduction steps (Python snippet or Rust test).
- The version of `rusty_alchemy`, Python, and OS used.

We aim to acknowledge reports within 48 hours and release a fix as soon as possible.

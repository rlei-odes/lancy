# Security Policy

## Supported versions

This repository holds the Lancy 1.0 line, in development. Security fixes go
to the `main` branch; there are no maintained release branches yet.

| Version | Supported |
| --- | --- |
| 1.0 development (`main`) | Yes |
| Lancy 0.x (separate repository) | Not covered by this policy |

## Reporting a vulnerability

Report a vulnerability privately, never in an issue, a pull request or a
commit message:

- With access to this repository: open a draft security advisory under
  **Security → Advisories → New draft security advisory**. Only the
  maintainers see it.
- Otherwise: contact the maintainer, [@rlei-odes](https://github.com/rlei-odes),
  and ask for a private channel before sending details.

Please include what is affected (component, route, file), how to reproduce
it, and what an attacker could reach with it. Leave out real data: examples
come from the synthetic corpora in `eval/corpus/`.

What happens next:

- The report is acknowledged within 5 working days.
- It is assessed and you hear whether it is accepted, with a plan for the
  fix, or declined, with the reason.
- An accepted vulnerability is fixed on `main`; the advisory is completed
  with the affected versions and the fix, and the reporter is credited if
  they wish.

## Dependencies

Dependabot watches the backend's Python dependencies (`backend/uv.lock`) and
the frontend's npm dependencies (`frontend/package-lock.json`) for known
vulnerabilities and opens a pull request with the fixed version. It opens no
routine version updates: new dependency versions are taken by hand, pinned,
and only once they are at least two weeks old (see `CLAUDE.md`); security
fixes are the exception. Container images (`backend/Dockerfile`,
`deploy/spark/`) are pinned by version or digest and updated by hand.

# Security Policy

## Supported versions

Security fixes are applied to the latest version on the default branch. Older releases may not receive fixes.

## Reporting a vulnerability

Please do not publish exploitable details in a public issue. Use GitHub's **Report a vulnerability** feature on this repository (Security → Advisories → Report a vulnerability) to contact the maintainer privately.

Include the affected version, impact, reproduction steps, and any relevant logs with secrets and personal data removed. Do not include real presentation files containing private information.

## Deployment guidance

- Run behind HTTPS and configure `CLUEFOLIO_USER` and `CLUEFOLIO_PASSWORD`.
- Keep dependencies updated and monitor security advisories.
- Apply outbound network restrictions at the hosting/network layer; application-level URL checks are defense-in-depth.
- Add rate limiting, abuse monitoring, and operational alerting before offering a public service.

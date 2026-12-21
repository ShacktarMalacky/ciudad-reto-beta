# Security policy

This project is an experimental prototype, not an audited production service. Do not use it to publish challenges involving money, private homes, personal data, or dangerous activities.

## Reporting a vulnerability
Do not publish secrets, exploit details, or private user data in a public issue. If GitHub Private Vulnerability Reporting is available for this repository, use it. Otherwise contact the repository owner privately through GitHub.

## Operational warnings
- Keep `SESSION_SECRET`, `ADMIN_TOKEN`, and any provider credentials out of the repository, issue tracker, and browser code.
- Anonymous visitor cookies are not strong identity; users can clear them. The current rate limits are not suitable as the only public-abuse protection.
- Use HTTPS, a persistent and backed-up database, access-controlled admin operations, and a supported map-tile provider for deployments.
- Do not deploy publicly until authentication/invite-only access, moderation operations, data-retention and privacy procedures, restore testing, and an independent security review are in place.

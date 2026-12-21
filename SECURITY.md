# Security policy

This project is an experimental prototype, not an audited production service. Do not use it to publish challenges involving money, private homes, personal data, or dangerous activities.

## Reporting a vulnerability
Do not publish secrets, exploit details, or private user data in a public issue. If GitHub Private Vulnerability Reporting is available for this repository, use it. Otherwise contact the repository owner privately through GitHub.

## Operational warnings
- Image uploads accept only JPEG, PNG, and WebP raster files, up to 4 MB and three images per challenge; the pilot also caps total active media at 256 MB and each visitor cookie at 32 MB by default. Files are decoded and re-encoded as WebP to discard EXIF and other source metadata; SVG and video uploads are not accepted.
- Images remain private and pending manual review until both image and challenge are approved. The API does not automatically detect nudity or explicit content; moderators must review every image. Rejected or hidden image files are deleted; rejecting or hiding a challenge removes its attached pending/approved images too. Only submit non-explicit images and avoid faces, private locations, IDs, or other personal information without consent.
- Keep `MEDIA_DIR` outside the static web root, private and on persistent storage; include it in backups together with the database. `MEDIA_DIR` is required in production mode.
- Keep `SESSION_SECRET`, `ADMIN_TOKEN`, and any provider credentials out of the repository, issue tracker, and browser code.
- Anonymous visitor cookies are not strong identity; users can clear them. The current rate limits are not suitable as the only public-abuse protection.
- Use HTTPS, a persistent and backed-up database, access-controlled admin operations, and a supported map-tile provider for deployments.
- Do not deploy publicly until authentication/invite-only access, moderation operations, data-retention and privacy procedures, restore testing, and an independent security review are in place.

# Security policy

## Supported version

Mission Control is pre-1.0. Security fixes target the current `main` branch.

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting for this repository when available. Do not include real tokens, private keys, customer records, or production notification payloads in an issue.

Include:

- affected commit or plugin version;
- the trust boundary involved;
- minimal reproduction steps using synthetic data;
- expected and actual behavior;
- impact and any known workaround.

## Deployment guidance

- Install only on a Hermes backend you trust with provider credentials.
- Keep Hermes and Hermes Desktop current.
- Use HTTPS for remote provider endpoints. Mission Control accepts plain HTTP only for loopback development endpoints.
- Restrict filesystem access to `$HERMES_HOME`; plugin-managed credentials rely on host permissions and are not application-encrypted.
- Treat status, read, and archive controls as real external mutations.
- Keep Buzz and external Multica CLI credentials outside the repository and outside Mission Control's own configuration.
- Run `scripts/check.sh` before installing a modified package.

## Public-repository guard

`scripts/verify_package.py` rejects common secret signatures, private key material, private hosts, absolute user paths, case-insensitive path collisions, internal control files, runtime state, logs, sessions, uploads, review packages, and environment files. This is a guardrail, not a substitute for reviewing the exact Git tree and history before publication.

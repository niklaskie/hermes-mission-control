# Contributing

Contributions are welcome when they preserve Mission Control's core boundary: a compact cockpit that delegates ownership and writes to the original provider.

## Before changing code

1. Read `PRODUCT.md`, `ARCHITECTURE.md`, and `SECURITY.md`.
2. Keep provider behavior explicit; do not invent a universal action where providers differ.
3. Never add credentials, real notifications, runtime state, user-specific paths, private hosts, or customer data.
4. Add or update tests for behavior changes.

## Verification

```bash
scripts/check.sh
```

The command runs the unit suite, Python compilation, Desktop ESM syntax validation, public-package checks, and Hermes Plugin Doctor.

## Pull requests

Keep changes scoped and explain:

- the user-visible behavior;
- provider mutation semantics;
- security and compatibility impact;
- checks run;
- any behavior that still requires a packaged Desktop visual smoke test.

Do not include generated caches, logs, screenshots with real data, or review artifacts.

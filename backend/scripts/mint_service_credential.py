"""Mint a signed, expiring service credential for an Integration_API caller.

Usage (from ``backend/``, with ``CINEROI_SERVICE_CREDENTIAL_SECRET`` set)::

    python scripts/mint_service_credential.py --caller workflow-system --days 30

The credential is printed to stdout (and nothing else), so it can be captured
by a secret store. It is sent by the caller as the ``X-Service-Credential``
header. The lifetime may not exceed ``CINEROI_SERVICE_CREDENTIAL_MAX_DAYS``
(default 90). The caller must also be listed in
``CINEROI_INTEGRATION_ALLOWED_CALLERS`` or requests are rejected; a warning is
printed to stderr when it is not. The secret and credential are never logged.

Exit codes: 0 success, 1 invalid arguments or configuration.
"""

from __future__ import annotations

import argparse
import sys
from datetime import timedelta
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.core.config import get_settings  # noqa: E402
from app.core.security import encode_service_credential  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--caller", required=True, help="Service caller name.")
    parser.add_argument(
        "--days",
        type=int,
        default=None,
        help="Validity in days (default: the configured maximum).",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    max_days = settings.service_credential_max_days
    days = args.days if args.days is not None else max_days
    caller = args.caller.strip()
    if not caller:
        print("error: --caller must not be empty.", file=sys.stderr)
        return 1
    if days < 1 or days > max_days:
        print(f"error: --days must be between 1 and {max_days}.", file=sys.stderr)
        return 1
    if not settings.service_credential_secret:
        print(
            "error: CINEROI_SERVICE_CREDENTIAL_SECRET is not set.",
            file=sys.stderr,
        )
        return 1
    if caller not in settings.integration_allowed_callers:
        print(
            f"warning: {caller!r} is not in CINEROI_INTEGRATION_ALLOWED_CALLERS; "
            "its requests will be rejected until it is added.",
            file=sys.stderr,
        )

    print(encode_service_credential(caller, expires_in=timedelta(days=days)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

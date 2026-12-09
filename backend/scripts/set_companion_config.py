"""Write a new ``companion`` configuration block as a new model version.

The Greenlighting Decision Companion reads its configuration (category
thresholds, fallback weights, IRR horizon / iteration limit, revenue basis,
routing tiers, FX override, ageing buckets) from
``model_versions.guardrail_params["companion"]``. Model versions are immutable,
so this script never edits an existing row. It reads the active version,
validates the new block with ``parse_companion_config`` (an invalid block never
reaches a version), then forks a new active version through
``ModelVersioningEngine.create_version`` with
``guardrail_params={**active.guardrail_params, "companion": block}``. The prior
version stays on disk and keeps stamping the outputs it produced.

Usage (from ``backend/``)
-------------------------
    # validate only, print what would change; no database write:
    python scripts/set_companion_config.py block.json --dry-run

    # validate and create the new active model version:
    python scripts/set_companion_config.py block.json

``block.json`` holds the companion block itself (see
``app/domain/companion_config.py`` for the shape), for example::

    {"irr_horizon_months": 48, "category_thresholds":
     {"a_plus_min": 90, "a_min": 75, "b_min": 60}}

With ``--dry-run`` the database is read (to show the diff against the active
block) only when reachable; if it is not, the diff is shown against the in-code
defaults and nothing is written.

Exit codes: 0 success, 1 invalid block or file, 2 database / state error.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

# Make ``app`` importable when run as a plain script from backend/.
_BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.domain.companion_config import (  # noqa: E402
    COMPANION_BLOCK_KEY,
    CompanionConfigError,
    config_to_dict,
    parse_companion_config,
    resolve_companion_config,
)


def load_block(path: Path) -> dict[str, Any]:
    """Read the JSON block from ``path``; raises :class:`CompanionConfigError`."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CompanionConfigError(f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise CompanionConfigError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise CompanionConfigError(f"{path} must contain a JSON object")
    return data


def diff_configs(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    """Human-readable per-key differences between two resolved config dicts."""
    lines: list[str] = []
    for key in sorted(set(old) | set(new)):
        if old.get(key) != new.get(key):
            lines.append(
                f"  {key}:\n    - {json.dumps(old.get(key), sort_keys=True)}"
                f"\n    + {json.dumps(new.get(key), sort_keys=True)}"
            )
    return lines


def validate_block(
    block: dict[str, Any], current_guardrail_params: Mapping[str, Any] | None
) -> tuple[dict[str, Any], list[str]]:
    """Validate ``block`` and return (resolved new config, diff lines vs current)."""
    new_cfg = config_to_dict(parse_companion_config(block))
    old_cfg = config_to_dict(resolve_companion_config(current_guardrail_params).config)
    return new_cfg, diff_configs(old_cfg, new_cfg)


async def _read_active_params() -> dict[str, Any] | None:
    from app.core.db import dispose_engine, session_scope
    from app.repositories.model_versions import ModelVersionRepository

    try:
        async with session_scope() as session:
            active = await ModelVersionRepository(session).get_active()
            return None if active is None else dict(active.guardrail_params or {})
    finally:
        await dispose_engine()


async def _create_version(block: dict[str, Any]) -> tuple[str, str | None]:
    """Fork the active version with the new block; returns (new id, prior id)."""
    from app.core.db import dispose_engine, session_scope
    from app.engines.model_versioning import ModelVersioningEngine
    from app.repositories.model_versions import ModelVersionRepository

    try:
        async with session_scope() as session:  # commits on success
            engine = ModelVersioningEngine(ModelVersionRepository(session))
            active = await engine.read_active()
            if active is None:
                raise LookupError("no active model version exists; seed the database first")
            new = await engine.create_version(
                talent_pedigree_weight=active.talent_pedigree_weight,
                narrative_trope_weight=active.narrative_trope_weight,
                guardrail_params={
                    **(active.guardrail_params or {}),
                    COMPANION_BLOCK_KEY: block,
                },
            )
            return str(new.model_version_id), str(active.model_version_id)
    finally:
        await dispose_engine()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="set_companion_config.py",
        description=(
            "Validate a companion configuration block and, unless --dry-run, "
            "create a new immutable active model version carrying it. Existing "
            "versions are never edited."
        ),
    )
    parser.add_argument("block_file", type=Path, help="JSON file containing the companion block")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate and print the diff against the active config; write nothing",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        block = load_block(args.block_file)
        parse_companion_config(block)  # validate before touching the database
    except CompanionConfigError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 1

    current: dict[str, Any] | None = None
    try:
        current = asyncio.run(_read_active_params())
    except Exception as exc:  # DB unreachable
        if not args.dry_run:
            print(f"ERROR: cannot read the active model version: {exc}", file=sys.stderr)
            return 2
        print("note: database unreachable; diffing against in-code defaults", file=sys.stderr)

    try:
        _, diff = validate_block(block, current)
    except CompanionConfigError as exc:  # existing active block itself invalid
        print(f"INVALID: {exc}", file=sys.stderr)
        return 1

    print("Block is valid.")
    print("Changes vs current config:" if diff else "No changes vs current config.")
    for line in diff:
        print(line)
    if args.dry_run:
        print("Dry run: nothing written.")
        return 0

    try:
        new_id, prior_id = asyncio.run(_create_version(block))
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"Created active model version {new_id} (supersedes {prior_id}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

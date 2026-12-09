"""Documentation hygiene checks (Requirements 21.6, 21.9).

- Touched documents contain no email addresses.
- docs/INTEGRATION.md exists and names both integration endpoints.
- Nothing under Alter_req/ is tracked or modified in version control.
  (Alter_req/ is intentionally untracked; its contents are never read here.)
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]

TOUCHED_DOCS = [
    "CineROI_AI_Calculations_Reference.md",
    "CineROI_AI_Architecture_And_Data_Flow.md",
    "CineROI_AI_Complete_Knowledge_Base.md",
    "docs/INTEGRATION.md",
    "docs/PRODUCTION.md",
    "docs/OVERVIEW.md",
    "README.md",
    "frontend/app/guide/page.tsx",
]

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")

EVALUATIONS_RE = re.compile(r"/api/v1/integration/v1/titles/\{external_id\}/evaluations(?![A-Za-z0-9_])")
EVALUATION_RE = re.compile(r"/api/v1/integration/v1/titles/\{external_id\}/evaluation(?![A-Za-z0-9_])")


@pytest.mark.parametrize("relpath", TOUCHED_DOCS)
def test_touched_document_has_no_email_addresses(relpath: str) -> None:
    path = REPO_ROOT / relpath
    if not path.exists():
        pytest.skip(f"{relpath} not present in this checkout")
    text = path.read_text(encoding="utf-8", errors="replace")
    assert EMAIL_RE.findall(text) == []


def test_integration_doc_names_both_endpoints() -> None:
    path = REPO_ROOT / "docs" / "INTEGRATION.md"
    if not path.exists():
        # In the backend-only Docker image docs/ is not shipped.
        if not (REPO_ROOT / "frontend").exists() and not (REPO_ROOT / ".git").exists():
            pytest.skip("docs/ not available in this environment")
    assert path.is_file(), "docs/INTEGRATION.md must exist"
    text = path.read_text(encoding="utf-8")
    assert EVALUATIONS_RE.search(text), "submit endpoint missing"
    assert EVALUATION_RE.search(text), "read endpoint missing"


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_alter_req_untouched_in_version_control() -> None:
    if shutil.which("git") is None or not (REPO_ROOT / ".git").exists():
        pytest.skip("git or repository metadata unavailable")
    probe = _git("rev-parse", "--is-inside-work-tree")
    if probe.returncode != 0:
        pytest.skip("not inside a git work tree")

    tracked = _git("ls-files", "--", "Alter_req")
    assert tracked.returncode == 0, tracked.stderr
    assert tracked.stdout.strip() == "", "Alter_req/ must not be tracked"

    status = _git("status", "--porcelain", "--", "Alter_req")
    assert status.returncode == 0, status.stderr
    # Untracked ("??") entries are expected: the folder is intentionally untracked.
    changed = [ln for ln in status.stdout.splitlines() if ln and not ln.startswith("??")]
    assert changed == [], f"Alter_req/ differs from version control: {changed}"

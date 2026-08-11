from __future__ import annotations

from pathlib import Path


def test_readme_does_not_publish_reusable_operator_token() -> None:
    readme = Path("README.md").read_text(encoding="utf-8")

    assert "generate-a-random-32-plus-char-token" not in readme
    assert "Authorization: Bearer ${OPERATOR_TOKEN}" in readme
    assert "http://localhost:8000/visualizer" in readme
    assert "read-only pixel-world monitoring page" in readme

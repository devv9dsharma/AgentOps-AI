import json
import subprocess
import sys

import pytest

from agentops.fixture import create_fixture


def test_cli_tiny_baseline_and_half_up_rounding(tmp_path):
    fixture = tmp_path / "tiny"
    subprocess.run([sys.executable, "-m", "agentops", "fixture", "--output", str(fixture), "--tiny"],
                   check=True, capture_output=True)
    result = subprocess.check_output([
        sys.executable, "-m", "agentops", "baseline", "--fixture", str(fixture),
        "--metric", "aov", "--month", "2025-01", "--region", "north",
    ])
    assert json.loads(result) == [{"bucket": None, "value": "10.01", "orders": 2}]


def test_fixture_rerun_is_safe_and_checks_provenance(tmp_path):
    output = tmp_path / "fixture"
    first = create_fixture(output, seed=5, rows=12)
    assert create_fixture(output, seed=5, rows=12).manifest == first.manifest
    with pytest.raises(ValueError, match="different inputs"):
        create_fixture(output, seed=6, rows=12)
    (output / "sales.csv").write_text("modified")
    with pytest.raises(ValueError, match="hash mismatch"):
        create_fixture(output, seed=5, rows=12)

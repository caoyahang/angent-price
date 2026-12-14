import importlib.util
import json
import subprocess
import sys

import pytest

from semantic_mcp.samples import FIXTURES

SCRIPT = FIXTURES.parents[1] / "scripts" / "freeze_samples.py"
spec = importlib.util.spec_from_file_location("freeze_samples", SCRIPT)
freeze_samples = importlib.util.module_from_spec(spec)
spec.loader.exec_module(freeze_samples)
EXPORTED_AT = "2026-12-10T00:00:00+00:00"


@pytest.fixture
def sample_files():
    return {path.stem: json.loads(path.read_text(encoding="utf-8"))
            for path in sorted((FIXTURES / "frozen").glob("*.json"))}


def test_existing_file_is_refused_before_reading_database_config(tmp_path):
    target = tmp_path / "otb_hourly_35_20261212.json"
    target.write_text("original", encoding="utf-8")
    before = target.stat().st_mtime_ns
    result = subprocess.run([sys.executable, str(SCRIPT), "--output", str(tmp_path),
                             "--local-config", str(tmp_path / "absent")],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 1
    assert target.name in result.stderr
    assert "--output" in result.stderr and "--force" in result.stderr
    assert target.read_text(encoding="utf-8") == "original" and target.stat().st_mtime_ns == before
    freeze_samples.check_targets(tmp_path, [target.stem], force=True)


@pytest.mark.parametrize("problem,message", [
    ("missing_market", "2026-12-05 20 时档缺少市场行：OTA"),
    ("single_decision", "同店同抵达日样本不足两笔"),
    ("missing_explanation", "缺少同 task_id 的解释记录"),
])
def test_invalid_export_writes_no_files(tmp_path, sample_files, problem, message):
    legacy = sample_files["legacy_decisions_35_20261212"]
    anchor = next(row for row in legacy["decisions"] if row["id"] == 145719)
    if problem == "missing_market":
        data = sample_files["otb_hourly_35_20261212"]
        data["rows"] = [row for row in data["rows"]
                        if (row["capture_date"], row["capture_hour"], row["sub_market"]) != ("2026-12-05", 20, "OTA")]
    elif problem == "single_decision":
        legacy["decisions"] = [anchor]
    else:
        legacy["explanations"] = [row for row in legacy["explanations"] if row["task_id"] != anchor["task_id"]]
    with pytest.raises(ValueError, match=message):
        freeze_samples.write_samples(tmp_path, sample_files, EXPORTED_AT)
    assert list(tmp_path.iterdir()) == []


def test_export_refuses_replacement_without_force(tmp_path, sample_files):
    freeze_samples.write_samples(tmp_path, sample_files, EXPORTED_AT)
    target = tmp_path / "hotel_basic_config.json"
    original = target.read_bytes()
    data = sample_files["hotel_basic_config"]
    data["rows"].pop()
    data["row_count"] = len(data["rows"])
    with pytest.raises(ValueError, match="拒绝覆盖"):
        freeze_samples.write_samples(tmp_path, sample_files, EXPORTED_AT)
    assert target.read_bytes() == original
    freeze_samples.write_samples(tmp_path, sample_files, EXPORTED_AT, force=True)
    assert json.loads(target.read_bytes())["row_count"] == data["row_count"]
    assert {p.stem for p in tmp_path.iterdir()} == sample_files.keys()

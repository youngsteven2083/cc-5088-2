"""独立样例存取：把场景输入与当次输出一起落盘，重开后可回查。

样例文件为自描述 JSON（``pollination-sample/1``），同时保存场景定义、
仿真结果（连线/种子/访花/负载）与独立参照核对结论，不依赖代码库状态。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .model import Scenario
from .engine import run_scenario
from .results import ScenarioResult
from .reference import compare_result, audit_result

SAMPLE_FORMAT = "pollination-sample/1"
SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"


def safe_filename(name: str) -> str:
    name = name.strip()
    kept = re.sub(r"[^\w一-鿿\-]+", "_", name, flags=re.UNICODE)
    kept = kept.strip("_")
    return kept or "sample"


def samples_dir() -> Path:
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    return SAMPLES_DIR


def save_sample(name: str, scenario: Scenario,
                result: Optional[ScenarioResult] = None,
                samples_directory: Optional[Path] = None,
                policy: Optional[str] = None,
                combo_id: Optional[str] = None) -> Path:
    directory = Path(samples_directory) if samples_directory else samples_dir()
    directory.mkdir(parents=True, exist_ok=True)
    if result is None:
        result = run_scenario(scenario, policy=policy or scenario.default_policy, combo_id=combo_id)
    reference_check = compare_result(scenario, result)
    problems = audit_result(scenario, result)
    envelope = {
        "format": SAMPLE_FORMAT,
        "name": name,
        "scenario_id": scenario.id,
        "scenario_name": scenario.name,
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "scenario": scenario.to_dict(),
        "result": result.to_dict(),
        "reference_check": {
            "match": reference_check["match"],
            "engine_count": reference_check["engine_count"],
            "reference_count": reference_check["reference_count"],
            "only_in_engine": reference_check["only_in_engine"],
            "only_in_reference": reference_check["only_in_reference"],
        },
        "audit_problems": problems,
    }
    path = directory / f"{safe_filename(name)}.json"
    path.write_text(json.dumps(envelope, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _envelope_summary(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    result = data.get("result", {})
    edge_count = sum(len(s.get("edges", [])) for s in result.get("seasons", []))
    seed_count = sum(len(s.get("seeds", [])) for s in result.get("seasons", []))
    return {
        "file": path.name,
        "path": str(path),
        "name": data.get("name", path.stem),
        "format": data.get("format"),
        "scenario_id": data.get("scenario_id"),
        "scenario_name": data.get("scenario_name"),
        "saved_at": data.get("saved_at"),
        "edge_count": edge_count,
        "seed_count": seed_count,
        "reference_match": data.get("reference_check", {}).get("match"),
        "audit_problem_count": len(data.get("audit_problems", [])),
    }


def list_samples(samples_directory: Optional[Path] = None) -> list[dict[str, Any]]:
    directory = Path(samples_directory) if samples_directory else SAMPLES_DIR
    if not directory.exists():
        return []
    items = []
    for path in sorted(directory.glob("*.json")):
        try:
            items.append(_envelope_summary(path))
        except (json.JSONDecodeError, OSError):
            continue
    return items


def load_sample(name_or_file: str, samples_directory: Optional[Path] = None) -> dict[str, Any]:
    directory = Path(samples_directory) if samples_directory else SAMPLES_DIR
    candidate = Path(name_or_file)
    if candidate.is_file():
        path = candidate
    else:
        path = directory / f"{safe_filename(name_or_file)}.json"
        if not path.exists():
            path = directory / name_or_file
    if not path.is_file():
        raise FileNotFoundError(f"样例不存在: {name_or_file}")
    return json.loads(path.read_text(encoding="utf-8"))


def save_envelope_from_dict(name: str, scenario_dict: dict[str, Any],
                            result_dict: dict[str, Any],
                            samples_directory: Optional[Path] = None) -> Path:
    """供 Web 层使用：前端已提交场景与结果时直接封盘（仍补审计摘要）。"""
    directory = Path(samples_directory) if samples_directory else samples_dir()
    directory.mkdir(parents=True, exist_ok=True)
    envelope = {
        "format": SAMPLE_FORMAT,
        "name": name,
        "scenario_id": scenario_dict.get("id"),
        "scenario_name": scenario_dict.get("name"),
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "scenario": scenario_dict,
        "result": result_dict,
    }
    path = directory / f"{safe_filename(name)}.json"
    path.write_text(json.dumps(envelope, ensure_ascii=False, indent=2), encoding="utf-8")
    return path

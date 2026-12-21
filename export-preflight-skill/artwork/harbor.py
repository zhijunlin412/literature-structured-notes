# -*- coding: utf-8 -*-
"""平台统一约定 result.json 的收尾：case 定位、合同字段镜像、产物清单。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def find_case(req_path: Path):
    """按 Harbor 惯例定位 case.json / task.md；找不到则返回 (None, None)。"""
    env_case = os.environ.get("HARBOR_CASE")
    env_task = os.environ.get("HARBOR_TASK")
    candidates = []
    if env_case and env_task:
        candidates.append((Path(env_case), Path(env_task)))
    for directory in (Path(req_path).resolve().parent, Path("/input")):
        candidates.append((directory / "case.json", directory / "task.md"))
    for case, task in candidates:
        try:
            if case.is_file() and task.is_file():
                return case, task
        except OSError:
            continue
    return None, None


def contract_fields(contract):
    if contract is None:
        return []
    if isinstance(contract, list):
        return [
            item if isinstance(item, str) else item.get("name")
            for item in contract
            if isinstance(item, str) or (isinstance(item, dict) and item.get("name"))
        ]
    if not isinstance(contract, dict):
        return []
    for key in ("fields", "properties", "outputs"):
        if key in contract:
            return contract_fields(contract[key])
    for key in ("required", "required_fields"):
        if isinstance(contract.get(key), list):
            return contract_fields(contract[key])
    metadata = {"title", "description", "type", "version", "$schema",
                "additionalProperties"}
    return [key for key in contract if key not in metadata]


def _artifact_link(name: str, output_dir: Path):
    lowered = name.lower()
    if "preflight" in lowered and (output_dir / "preflight.json").is_file():
        return "preflight.json"
    if "audit" in lowered and (output_dir / "audit.json").is_file():
        return "audit.json"
    tokens = {
        "artwork": (".tif", ".tiff", ".pdf", ".eps"),
        "figure": (".tif", ".tiff", ".pdf", ".eps"),
        "image": (".tif", ".tiff", ".pdf", ".eps"),
        "plot": (".tif", ".tiff", ".pdf", ".eps"),
        "export": (".tif", ".tiff", ".pdf", ".eps"),
        "output": (".tif", ".tiff", ".pdf", ".eps"),
        "tiff": (".tif", ".tiff"),
        "pdf": (".pdf",),
        "eps": (".eps",),
    }
    matching = {suffix for token, suffixes in tokens.items()
                if token in lowered for suffix in suffixes}
    if matching:
        candidates = sorted(
            p for p in output_dir.iterdir()
            if p.is_file() and p.suffix.lower() in matching
        )
        if len(candidates) == 1:
            return candidates[0].name
    stems = [name]
    for suffix in ("_path", "_file", "_output", "_artifact"):
        if name.endswith(suffix):
            stems.append(name[: -len(suffix)])
    for stem in stems:
        for ext in (".json", ".md", ".txt", ".csv", ".tif", ".tiff", ".pdf", ".eps"):
            candidate = output_dir / (stem + ext)
            if candidate.is_file() and candidate.name != "result.json":
                return candidate.name
    return None


def finalize_result(output_dir, req_path, req, preflight, target, ops) -> dict:
    output_dir = Path(output_dir)
    case_path, task_path = find_case(req_path)
    artifact_exists = target is not None and Path(target).is_file()
    all_pass = bool(preflight.get("all_pass"))
    status = "success" if (all_pass and artifact_exists) else (
        "partial" if artifact_exists else "failed"
    )

    result = {
        "case_id": (req or {}).get("case_id"),
        "status": status,
        "all_pass": all_pass,
        "summary": (
            "导出与实测预检全部通过。"
            if all_pass else "存在未通过的实测检查项，详见 preflight.json。"
        ),
        "file": req["file_name"] if req else (Path(target).name if target else None),
        "preflight": "preflight.json",
        "audit": "audit.json",
        # 平台/清单常用字段镜像（与 preflight.json 同源）
        "failures": list(preflight.get("failures") or []),
        "limitations": list(preflight.get("limitations") or []),
        "status_summary": preflight.get("status_summary"),
        "files": {
            "artwork": req["file_name"] if req else (Path(target).name if target else None),
            "preflight": "preflight.json",
            "result": "result.json",
        },
        "outputs": [
            req["file_name"] if req else (Path(target).name if target else None),
            "preflight.json",
            "result.json",
        ],
        "errors": [],
    }
    unresolved = []
    fields = []
    if case_path is not None:
        try:
            case = _load_json(case_path)
            case_id = case.get("case_id", case.get("id"))
            result["case_id"] = str(case_id) if case_id is not None else None
            fields = contract_fields(case.get("output_contract"))
            for name in fields:
                if result.get(name) is None:
                    link = _artifact_link(name, output_dir)
                    result[name] = link
                    if link is None:
                        unresolved.append(name)
        except Exception as exc:
            unresolved.append(f"case.json 解析失败: {exc}")
    if unresolved:
        if result["status"] == "success":
            result["status"] = "partial"
        result["uncertainty"] = ["未解析的合同字段: " + ", ".join(unresolved)]

    artifacts = []
    for path in sorted(output_dir.rglob("*")):
        if path.is_file() and not path.is_symlink() and path.name != "result.json":
            artifacts.append({
                "path": path.relative_to(output_dir).as_posix(),
                "bytes": path.stat().st_size,
                "sha256": sha256(path),
            })
    result["artifacts"] = artifacts
    result["output_contract_fields"] = fields
    result["unresolved_contract_fields"] = unresolved
    result["contract_complete"] = not unresolved

    (output_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return result

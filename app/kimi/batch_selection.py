"""KIMI GEO 批次显式选择与恢复前检查（不会执行网络请求）。"""
from __future__ import annotations

import json
from pathlib import Path
from collections.abc import Callable, Sequence

from app.kimi.checkpoint import RESUMABLE_BATCH_STATUSES
from app.kimi.geo_contract import build_task_id, to_geo_mode


def _read_object(path: Path) -> dict:
    with path.open("r", encoding="utf-8-sig") as f:
        value = json.load(f)
    if not isinstance(value, dict):
        raise ValueError(f"JSON 不是对象：{path}")
    return value


def list_resumable_batches(root_dir: str | Path, product_name: str) -> list[dict]:
    """列出该产品所有未完成批次，不受 active_batch.json 单一指针限制。"""
    root = Path(root_dir)
    if not root.exists():
        return []
    candidates = []
    for meta_path in root.glob("*/batch_meta.json"):
        try:
            meta = _read_object(meta_path)
            if (
                meta.get("batch_id") != meta_path.parent.name
                or meta.get("product") != product_name
                or meta.get("status") not in RESUMABLE_BATCH_STATUSES
            ):
                continue
            candidates.append(meta)
        except (OSError, ValueError, json.JSONDecodeError):
            # 不把损坏的元数据当作可恢复批次；原文件不动。
            continue
    candidates.sort(key=lambda meta: str(meta.get("updated_at") or ""), reverse=True)
    return candidates


def validate_resume_tasks(root_dir: str | Path, batch_id: str, tasks: Sequence) -> None:
    """恢复前阻断任务数不符、题库变化、意外旧 task_id 的混批。"""
    batch_dir = Path(root_dir) / batch_id
    meta = _read_object(batch_dir / "batch_meta.json")
    if meta.get("batch_id") != batch_id:
        raise ValueError("Checkpoint 的 batch_id 与目录不一致")
    if meta.get("status") not in RESUMABLE_BATCH_STATUSES:
        raise ValueError("该批次不是可恢复状态")

    expected: dict[str, tuple[str, str, str]] = {}
    for task in tasks:
        mode_code = to_geo_mode(task.mode)
        task_id = build_task_id(batch_id, task.question_id, mode_code)
        if task_id in expected:
            raise ValueError(f"题库中存在重复 task_id：{task_id}")
        expected[task_id] = (task.question_id, task.question, mode_code)

    if meta.get("planned_count") != len(expected):
        raise ValueError(
            f"历史任务数 {meta.get('planned_count')} 与当前题库 "
            f"{len(expected)} 不一致；禁止恢复混批"
        )

    saved = list((batch_dir / "results").glob("*.json"))
    for path in saved:
        if path.stem not in expected:
            raise ValueError(
                f"发现不属于当前题库的历史任务 {path.name}；"
                "可能修改过题目，禁止恢复混批"
            )
        row = _read_object(path)
        qid, question, mode = expected[path.stem]
        if (
            row.get("task_id") != path.stem
            or row.get("question_id") != qid
            or row.get("question") != question
            or row.get("mode_code") != mode
            or row.get("batch_id") != batch_id
        ):
            raise ValueError(f"历史任务记录与当前题库不一致：{path.name}")
    print(f"[RESUME VALIDATED] {batch_id} | 已有结果 {len(saved)}/{len(expected)}")


def select_batch(
    *,
    root_dir: str | Path,
    package_root: str | Path,
    new_batch_id: str,
    product_name: str,
    tasks: Sequence,
    input_fn: Callable[[str], str] = input,
) -> tuple[str, bool]:
    """必须明确选择 N 或 R；永不根据 active_batch 自动决定。"""
    root = Path(root_dir)
    package_dir = Path(package_root)
    root.mkdir(parents=True, exist_ok=True)
    candidates = list_resumable_batches(root, product_name)

    print("\n" + "=" * 60)
    print("请选择批次操作（不自动恢复旧批次）")
    print(f"[N] 新建批次：{new_batch_id}")
    print(f"[R] 恢复未完成批次（发现 {len(candidates)} 个）")
    print("[Q] 退出")
    print("=" * 60)

    while True:
        action = input_fn("请选择 [N/R/Q]：").strip().upper()
        if action == "Q":
            raise SystemExit(0)
        if action == "N":
            if (
                (root / new_batch_id).exists()
                or (package_dir / new_batch_id).exists()
                or (package_dir / f"{new_batch_id}.zip").exists()
            ):
                raise FileExistsError(f"新批次 ID 已存在，禁止覆盖：{new_batch_id}")
            print(f"[NEW BATCH] {new_batch_id}")
            return new_batch_id, False
        if action == "R":
            if not candidates:
                print("没有可恢复的历史批次，请选 N 或 Q。")
                continue
            print("\n可恢复的历史批次：")
            for i, meta in enumerate(candidates, start=1):
                print(
                    f"{i}. {meta['batch_id']} | {meta['status']} | "
                    f"{meta.get('success_count', '?')}/{meta.get('planned_count', '?')} 成功 | "
                    f"更新于 {meta.get('updated_at', '未知')}"
                )
            selection = input_fn("输入要恢复的序号（0 返回）：").strip()
            if selection == "0":
                continue
            if not selection.isdigit() or not 1 <= int(selection) <= len(candidates):
                print("序号无效，返回批次操作菜单。")
                continue
            batch_id = str(candidates[int(selection) - 1]["batch_id"])
            validate_resume_tasks(root, batch_id, tasks)
            confirmation = input_fn(f"确认恢复 {batch_id}？请输入完整批次 ID：").strip()
            if confirmation != batch_id:
                print("批次 ID 未确认，已取消恢复。")
                continue
            print(f"[RESUME BATCH] {batch_id}")
            return batch_id, True
        print("请输入 N（新建）、R（恢复）或 Q（退出）。")

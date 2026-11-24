"""批次选择的无网络回归测试，不触发 KIMI 对话。"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.kimi.batch_selection import (
    list_resumable_batches,
    select_batch,
    validate_resume_tasks,
)
from app.kimi.geo_contract import build_task_id, to_geo_mode
from app.kimi.types import KimiMode


BATCH = "kimi_hongmao_yaojiu_20261028_125144"
NEW = "kimi_hongmao_yaojiu_20261124_164200"
PRODUCT = "鸿茅药酒"


def task(question="测试问题"):
    return SimpleNamespace(question_id="kimiq_001_test", question=question, mode=KimiMode.STANDARD)


def write_batch(root: Path, batch_id=BATCH, *, planned=1, status="interrupted") -> Path:
    folder = root / batch_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "batch_meta.json").write_text(
        json.dumps({
            "batch_id": batch_id, "product": PRODUCT, "status": status,
            "planned_count": planned, "success_count": 0,
            "updated_at": "2026-10-28T04:00:00+00:00",
        }, ensure_ascii=False), encoding="utf-8"
    )
    return folder


def choice(inputs):
    iterator = iter(inputs)
    return lambda prompt: next(iterator)


def test_new_ignores_stale_active_pointer(tmp_path):
    root = tmp_path / "checkpoints"
    write_batch(root)
    (root / "active_batch.json").write_text(json.dumps({"batch_id": BATCH}), encoding="utf-8")
    assert select_batch(
        root_dir=root, package_root=tmp_path / "package", new_batch_id=NEW,
        product_name=PRODUCT, tasks=[task()], input_fn=choice(["N"]),
    ) == (NEW, False)
    assert (root / BATCH / "batch_meta.json").is_file()


def test_resume_requires_explicit_batch_id(tmp_path):
    root = tmp_path / "checkpoints"
    write_batch(root)
    assert select_batch(
        root_dir=root, package_root=tmp_path / "package", new_batch_id=NEW,
        product_name=PRODUCT, tasks=[task()], input_fn=choice(["R", "1", BATCH]),
    ) == (BATCH, True)


def test_resume_rejects_mismatched_task_count(tmp_path):
    root = tmp_path / "cp"
    write_batch(root, planned=160)
    with pytest.raises(ValueError, match="任务数"):
        validate_resume_tasks(root, BATCH, [task()])


def test_resume_rejects_changed_question_even_when_task_count_same(tmp_path):
    root = tmp_path / "cp"
    folder = write_batch(root)
    (folder / "results").mkdir()
    old = task(question="历史问题")
    old_id = build_task_id(BATCH, old.question_id, to_geo_mode(old.mode))
    (folder / "results" / f"{old_id}.json").write_text(
        json.dumps({
            "task_id": old_id, "question_id": old.question_id,
            "question": old.question, "mode_code": "quick", "batch_id": BATCH,
        }, ensure_ascii=False), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="不一致"):
        validate_resume_tasks(root, BATCH, [task(question="修改后问题")])


def test_resume_rejects_unexpected_old_task_id(tmp_path):
    root = tmp_path / "cp"
    folder = write_batch(root)
    (folder / "results").mkdir()
    (folder / "results" / "old_task.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="不属于当前题库"):
        validate_resume_tasks(root, BATCH, [task()])


def test_new_refuses_to_overwrite_any_existing_batch(tmp_path):
    root = tmp_path / "cp"
    package = tmp_path / "package"
    package.mkdir()
    (package / f"{NEW}.zip").write_bytes(b"historical")
    with pytest.raises(FileExistsError, match="禁止覆盖"):
        select_batch(root_dir=root, package_root=package, new_batch_id=NEW,
                     product_name=PRODUCT, tasks=[task()], input_fn=choice(["N"]))
    assert (package / f"{NEW}.zip").read_bytes() == b"historical"


def test_list_only_resumable_matching_product(tmp_path):
    root = tmp_path / "cp"
    write_batch(root, BATCH)
    write_batch(root, "some_completed", status="completed")
    write_batch(root, "some_running", status="running")
    other = write_batch(root, "some_other", status="interrupted")
    data = json.loads((other / "batch_meta.json").read_text(encoding="utf-8"))
    data["product"] = "天益寿气血固本"
    (other / "batch_meta.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    found = list_resumable_batches(root, PRODUCT)
    assert {m["batch_id"] for m in found} == {BATCH, "some_running"}


def test_cannot_resume_without_confirmation(tmp_path):
    root = tmp_path / "cp"
    write_batch(root)
    # 用户不确认后选择 Q，必须退出且不初始化历史批次。
    with pytest.raises(SystemExit):
        select_batch(root_dir=root, package_root=tmp_path / "package", new_batch_id=NEW,
                     product_name=PRODUCT, tasks=[task()], input_fn=choice(["R", "1", "不确认", "Q"]))

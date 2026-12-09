from __future__ import annotations

import json
from dataclasses import dataclass


class SplitError(ValueError):
    pass


@dataclass
class Cluster:
    key: str
    task_ids: list[str]
    evidence: list[dict]
    hypothesis: str = ""
    split: str = "dev"


_DEV = "dev"
_TEST_RESULT = "test_result"
_FAIL_WORDS = {"fail", "failed", "failure", "error", "errored", "timeout", "wrong"}
_PASS_WORDS = {"pass", "passed", "success", "ok", "resolved"}


# --------------------------------------------------------------------------- #
# Tiện ích nội bộ
# --------------------------------------------------------------------------- #
def _check_split(row: dict, where: str) -> None:
    """Ném SplitError nếu row thiếu split hoặc split khác dev."""
    if not isinstance(row, dict):
        raise ValueError(f"{where}: row phải là object JSON, nhận {type(row).__name__}")
    if "split" not in row:
        raise SplitError(f"{where}: thiếu trường split")
    if row["split"] != _DEV:
        raise SplitError(f"{where}: split={row['split']!r}, chỉ chấp nhận {_DEV!r}")


def _event_of(row: dict):
    """Lấy event của row: ưu tiên row['event'], nếu không có thì cả row."""
    ev = row.get("event")
    return ev if ev is not None else row


def _event_type(row: dict) -> str | None:
    ev = row.get("event")
    if isinstance(ev, str):
        return ev
    if isinstance(ev, dict):
        t = ev.get("type", ev.get("kind"))
        if t is not None:
            return t
    return row.get("type", row.get("kind"))


def _outcome(obj: dict) -> bool | None:
    """True = đạt, False = trượt, None = không rõ."""
    for k in ("passed", "pass", "success", "ok", "resolved"):
        v = obj.get(k)
        if isinstance(v, bool):
            return v
    for k in ("status", "outcome", "result", "verdict"):
        v = obj.get(k)
        if isinstance(v, str):
            s = v.strip().lower()
            if s in _FAIL_WORDS:
                return False
            if s in _PASS_WORDS:
                return True
    return None


def _row_outcome(row: dict) -> bool | None:
    ev = row.get("event")
    if isinstance(ev, dict):
        res = _outcome(ev)
        if res is not None:
            return res
    return _outcome(row)


def _first(rows: list[dict], *keys: str):
    """Giá trị đầu tiên (theo thứ tự trace) có mặt cho một trong các khóa."""
    for r in rows:
        for k in keys:
            ev = r.get("event")
            if isinstance(ev, dict) and ev.get(k) not in (None, "", []):
                return ev[k]
            if r.get(k) not in (None, "", []):
                return r[k]
    return None


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #
def load_dev_trace(path: str) -> list[dict]:
    """Đọc tệp UTF-8 JSONL tại path, trả danh sách object theo thứ tự tệp.

    Bỏ dòng trắng, tệp rỗng cho danh sách rỗng. Một dòng thiếu split hoặc
    có split khác dev làm hỏng cả lượt đọc và gây SplitError. Tệp thiếu gây
    OSError, JSON lỗi gây ValueError. Ví dụ 2 dòng dev và 1 dòng trắng cho 2 row.

    Xem docs/GUIDE.md § CP1, docs/CONTRACTS.md § Tác vụ và trace.
    """
    rows: list[dict] = []
    with open(path, "r", encoding="utf-8") as fh:  # OSError tự lan ra
        for lineno, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:  # là ValueError
                raise ValueError(f"{path}:{lineno}: JSON lỗi: {exc.msg}") from exc
            _check_split(obj, f"{path}:{lineno}")
            rows.append(obj)
    return rows


def cluster_failures(rows: list[dict], min_size: int = 3) -> list[Cluster]:
    """Nhận trace dev và kích thước cụm tối thiểu, trả các Cluster tất định.

    Cụm dùng khóa family:tag đầu tiên, chỉ gồm tác vụ trượt, tính task_id
    duy nhất. Evidence lưu tối thiểu 2 event test_result thật dưới dạng
    {task_id, split, event}. hypothesis ban đầu rỗng. Loại cụm nhỏ hoặc
    thiếu evidence. Từ chối split khác dev bằng SplitError và min_size < 1
    bằng ValueError. Ví dụ 3 tác vụ cùng họ và tag đủ evidence tạo 1 cụm
    với min_size=3, còn 2 tác vụ tạo 0 cụm.

    Xem docs/GUIDE.md § CP1, docs/CONTRACTS.md § Hàm học viên.
    """
    if isinstance(min_size, bool) or not isinstance(min_size, int):
        raise ValueError(f"min_size phải là số nguyên, nhận {min_size!r}")
    if min_size < 1:
        raise ValueError(f"min_size phải >= 1, nhận {min_size}")

    # Kiểm tra split cho toàn bộ input trước khi làm gì khác.
    for i, row in enumerate(rows):
        _check_split(row, f"row {i}")

    # Gom row theo task_id, giữ thứ tự trace.
    by_task: dict[str, list[dict]] = {}
    for row in rows:
        tid = row.get("task_id")
        if tid is None:
            ev = row.get("event")
            tid = ev.get("task_id") if isinstance(ev, dict) else None
        if tid in (None, ""):
            continue
        by_task.setdefault(str(tid), []).append(row)

    # Xác định tác vụ trượt + khóa cụm + evidence thật.
    groups: dict[str, dict[str, list[dict]]] = {}  # key -> {task_id: evidence}
    for tid, trows in by_task.items():
        test_rows = [r for r in trows if _event_type(r) == _TEST_RESULT]

        # Kết quả cấp tác vụ nếu có, nếu không dùng test_result cuối cùng.
        task_level = [
            r for r in trows
            if _event_type(r) != _TEST_RESULT and _row_outcome(r) is not None
        ]
        if task_level:
            failed = _row_outcome(task_level[-1]) is False
        elif test_rows:
            last = next(
                (_row_outcome(r) for r in reversed(test_rows) if _row_outcome(r) is not None),
                None,
            )
            failed = last is False
        else:
            failed = False
        if not failed:
            continue

        family = _first(trows, "family")
        tags = _first(trows, "failed_tags", "tags")
        if isinstance(tags, str):
            tags = [tags]
        if not family or not isinstance(tags, (list, tuple)) or not tags:
            continue
        key = f"{family}:{tags[0]}"

        # Event test_result trượt: lấy từ danh sách row["events"] (schema TraceRow),
        # và cả các row tự là một event test_result.
        evidence = [
            {"task_id": tid, "split": r["split"], "event": ev}
            for r in trows
            for ev in (r.get("events") or [])
            if isinstance(ev, dict) and ev.get("type") == _TEST_RESULT and _outcome(ev) is False
        ] + [
            {"task_id": tid, "split": r["split"], "event": _event_of(r)}
            for r in test_rows
            if _row_outcome(r) is False
        ]
        groups.setdefault(key, {})[tid] = evidence

    clusters: list[Cluster] = []
    for key in sorted(groups):
        members = groups[key]
        task_ids = sorted(members)
        if len(task_ids) < min_size:
            continue
        evidence = [ev for tid in task_ids for ev in members[tid]]
        if len(evidence) < 2:
            continue
        clusters.append(Cluster(key=key, task_ids=task_ids, evidence=evidence))
    return clusters
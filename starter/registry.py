from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

# Giữ nguyên tên smoke ở mức module: test thay hàm này bằng bản giả.
# Cho sẵn thêm: harness.registry_ops.snapshot(registry_dir, version) kiểm schema
# state, checksum memory và manifest <version>.sha256.json; harness.contracts có
# file_hash, tree_hash, write_json, atomic_text; tools.lock có verify.
from harness.registry_ops import ReleaseBlocked, smoke, smoke_label
from harness.registry_ops import snapshot
from harness.contracts import atomic_text, file_hash, tree_hash, write_json
from tools import lock as lock_tools


_RELEASE_VERSION = "v1"
_ACTIVE = "ACTIVE"
_STATE = "state.json"
_MEMORY = "memory.jsonl"


# --------------------------------------------------------------------------- #
# Tiện ích
# --------------------------------------------------------------------------- #
def _load_json(path: Path, what: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ReleaseBlocked(f"không đọc được {what} ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise ReleaseBlocked(f"{what} phải là object JSON: {path}")
    return data


def _pick(d: dict, *keys):
    for k in keys:
        if isinstance(d, dict) and d.get(k) is not None:
            return d[k]
    return None


def _read_active(registry: Path) -> str | None:
    p = registry / _ACTIVE
    try:
        return p.read_text(encoding="utf-8").strip() or None
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ReleaseBlocked(f"không đọc được {p}: {exc}") from exc


def _write_active(registry: Path, version: str) -> None:
    atomic_text(registry / _ACTIVE, version + "\n")


def _run_smoke(*args) -> tuple[dict, str]:
    """Gọi smoke qua tên module-level (để test thay được) và kiểm kết quả."""
    try:
        res = smoke(*args)
    except ReleaseBlocked:
        raise
    except Exception as exc:
        raise ReleaseBlocked(f"smoke lỗi: {exc}") from exc
    if not isinstance(res, dict):
        raise ReleaseBlocked(f"smoke trả kết quả không hợp lệ: {res!r}")
    passed, total = res.get("passed"), res.get("total")
    label = smoke_label(res)
    ok = (isinstance(passed, int) and isinstance(total, int)
          and not isinstance(passed, bool) and not isinstance(total, bool)
          and total > 0 and passed == total)
    if not ok:
        raise ReleaseBlocked(f"smoke chưa đạt: {label}")
    return res, label


def _snapshot_path(result, registry_dir: Path, version: str) -> Path:
    if isinstance(result, (str, os.PathLike)):
        return Path(result)
    if isinstance(result, dict):
        p = _pick(result, "path", "dir", "snapshot_dir")
        if p is not None:
            return Path(p)
    p = getattr(result, "path", None)
    if p is not None:
        return Path(p)
    return Path(registry_dir) / version


# --------------------------------------------------------------------------- #
# release
# --------------------------------------------------------------------------- #
def release(version: str, gate_report: Path, lock: Path, approve: bool) -> dict:
    """Nhận phiên bản v1, đường dẫn biên bản gate, lock và phê duyệt tường minh.

    lock là <workspace>/results/lock.json, vì vậy workspace = lock.parent.parent
    và registry = workspace/"versions". Trình tự:

    1. Chặn khi approve khác True hoặc version khác "v1".
    2. tools.lock.verify(workspace, lock) xác minh ứng viên và PREREG còn khớp.
    3. Biên bản gate phải ACCEPT, exit_code 0, lock_hash bằng file_hash(lock),
       cand_hash và prereg_hash khớp lock.
    4. Chép candidates/<tên trong lock> sang thư mục tạm, ghi lại
       state.json.memory_sha256 = file_hash(memory.jsonl).
    5. smoke(thư mục tạm, workspace) trả {"passed": 3, "total": 3} mới đi tiếp.
    6. Tạo versions/v1 (đã có mà tree_hash khác thì chặn), ghi
       versions/v1.sha256.json = {"snapshot_hash": ...}, rồi atomic_text ACTIVE.

    Trả {"active": "v1", "smoke": "3/3", "snapshot_hash": ...}; smoke là chuỗi
    do smoke_label tạo. Mọi điều kiện không đạt ném ReleaseBlocked và giữ
    ACTIVE. Ví dụ smoke 2/3 chặn phát hành v1.

    Xem docs/GUIDE.md § CP5, docs/CONTRACTS.md § Registry.
    """
    # 1. Phê duyệt tường minh và đúng phiên bản.
    if approve is not True:
        raise ReleaseBlocked("thiếu phê duyệt tường minh (approve phải là True)")
    if version != _RELEASE_VERSION:
        raise ReleaseBlocked(f"chỉ phát hành {_RELEASE_VERSION!r}, nhận {version!r}")

    lock = Path(lock)
    gate_report = Path(gate_report)
    workspace = lock.parent.parent
    registry = workspace / "versions"

    # 2. Lock và PREREG còn khớp.
    try:
        verified = lock_tools.verify(workspace, lock)
    except ReleaseBlocked:
        raise
    except Exception as exc:
        raise ReleaseBlocked(f"lock không hợp lệ: {exc}") from exc
    if verified is False:
        raise ReleaseBlocked("lock không hợp lệ: verify trả False")

    lock_data = _load_json(lock, "lock")
    report = _load_json(gate_report, "biên bản gate")

    # 3. Biên bản gate.
    decision = _pick(report, "decision", "verdict", "result")
    if decision != "ACCEPT":
        raise ReleaseBlocked(f"gate không ACCEPT: {decision!r}")
    exit_code = report.get("exit_code")
    if isinstance(exit_code, bool) or exit_code != 0:
        raise ReleaseBlocked(f"gate exit_code={exit_code!r}, cần 0")
    try:
        lock_file_hash = file_hash(lock)
    except OSError as exc:
        raise ReleaseBlocked(f"không băm được lock: {exc}") from exc
    if report.get("lock_hash") != lock_file_hash:
        raise ReleaseBlocked("lock_hash trong biên bản gate không khớp tệp lock")
    for key in ("cand_hash", "prereg_hash"):
        if lock_data.get(key) is None or report.get(key) != lock_data.get(key):
            raise ReleaseBlocked(f"{key} trong biên bản gate không khớp lock")

    # 4. Chép ứng viên sang thư mục tạm, cập nhật checksum memory.
    cand_name = _pick(lock_data, "candidate", "cand_name", "candidate_name", "candidate_dir")
    if not isinstance(cand_name, str) or not cand_name.strip():
        raise ReleaseBlocked("lock thiếu tên ứng viên")
    cand_rel = Path(cand_name)
    if cand_rel.is_absolute() or ".." in cand_rel.parts:
        raise ReleaseBlocked(f"tên ứng viên không an toàn: {cand_name!r}")
    if cand_rel.parts and cand_rel.parts[0] == "candidates":
        cand_rel = Path(*cand_rel.parts[1:])
    cand_dir = workspace / "candidates" / cand_rel
    if cand_dir.is_symlink() or not cand_dir.is_dir():
        raise ReleaseBlocked(f"không tìm thấy ứng viên: {cand_dir}")

    try:
        registry.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ReleaseBlocked(f"không tạo được registry: {exc}") from exc

    tmp_root = Path(tempfile.mkdtemp(prefix=f".{version}.tmp-", dir=registry))
    try:
        staged = tmp_root / version
        try:
            shutil.copytree(cand_dir, staged, symlinks=True)
            state_path = staged / _STATE
            state = _load_json(state_path, "state.json của ứng viên")
            state["memory_sha256"] = file_hash(staged / _MEMORY)
            write_json(state_path, state)
        except ReleaseBlocked:
            raise
        except Exception as exc:
            raise ReleaseBlocked(f"không chuẩn bị được snapshot: {exc}") from exc

        # 5. Smoke phải đạt 3/3.
        res, label = _run_smoke(staged, workspace)
        if res.get("passed") != 3 or res.get("total") != 3:
            raise ReleaseBlocked(f"smoke chưa đạt 3/3: {label}")

        # 6. Tạo versions/v1 (hoặc xác nhận bản đã có trùng nội dung).
        target = registry / version
        staged_hash = tree_hash(staged)
        if target.exists() or target.is_symlink():
            if target.is_symlink() or not target.is_dir() or tree_hash(target) != staged_hash:
                raise ReleaseBlocked(f"{target} đã tồn tại với nội dung khác")
        else:
            try:
                os.replace(staged, target)       # cùng filesystem -> nguyên tử
            except OSError as exc:
                raise ReleaseBlocked(f"không tạo được {target}: {exc}") from exc

        snapshot_hash = tree_hash(target)
        if snapshot_hash != staged_hash:
            raise ReleaseBlocked("snapshot sau khi tạo không khớp bản đã smoke")
        write_json(registry / f"{version}.sha256.json", {"snapshot_hash": snapshot_hash})
        _write_active(registry, version)
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    return {"active": version, "smoke": label, "snapshot_hash": snapshot_hash}


# --------------------------------------------------------------------------- #
# rollback
# --------------------------------------------------------------------------- #
def rollback(to: str, registry_dir: Path) -> dict:
    """Nhận phiên bản đích và thư mục registry, trả biên bản khôi phục.

    snapshot(registry_dir, to) kiểm snapshot và state trước, sau đó
    smoke(đường dẫn snapshot) phải đạt, cuối cùng mới đổi ACTIVE nguyên tử bằng
    atomic_text. registry_dir có thể là bản nháp ngoài versions/, smoke mặc
    định lấy tác vụ từ workspace của lab. Trả active, smoke (chuỗi "3/3"),
    state_restored, state_sha256 (file_hash của state.json), memory_sha256
    (giá trị trong state). Nếu ACTIVE đã đúng đích, không ghi lại con trỏ và
    trả cùng biên bản. Snapshot thiếu, lỗi schema hoặc smoke trượt gây
    ReleaseBlocked. Ví dụ v1 về v0 cho active="v0", state_restored=True.

    Xem docs/GUIDE.md § CP5, docs/CONTRACTS.md § Registry.
    """
    registry_dir = Path(registry_dir)
    if not isinstance(to, str) or not to or "/" in to or "\\" in to or to in (".", ".."):
        raise ReleaseBlocked(f"phiên bản đích không hợp lệ: {to!r}")

    # Kiểm snapshot + state trước mọi thứ khác.
    try:
        snap = snapshot(registry_dir, to)
    except ReleaseBlocked:
        raise
    except Exception as exc:
        raise ReleaseBlocked(f"snapshot {to} không hợp lệ: {exc}") from exc
    snap_dir = _snapshot_path(snap, registry_dir, to)
    if snap_dir.is_symlink() or not snap_dir.is_dir():
        raise ReleaseBlocked(f"không tìm thấy snapshot {to}: {snap_dir}")

    state_path = snap_dir / _STATE
    state = _load_json(state_path, f"state.json của {to}")
    memory_sha256 = state.get("memory_sha256")
    if not isinstance(memory_sha256, str) or not memory_sha256:
        raise ReleaseBlocked(f"state.json của {to} thiếu memory_sha256")
    try:
        state_sha256 = file_hash(state_path)
    except OSError as exc:
        raise ReleaseBlocked(f"không băm được state.json: {exc}") from exc

    # Smoke phải đạt.
    _, label = _run_smoke(snap_dir)

    # Đổi ACTIVE nguyên tử, bỏ qua nếu đã đúng đích.
    if _read_active(registry_dir) != to:
        _write_active(registry_dir, to)

    return {
        "active": to,
        "smoke": label,
        "state_restored": True,
        "state_sha256": state_sha256,
        "memory_sha256": memory_sha256,
    }
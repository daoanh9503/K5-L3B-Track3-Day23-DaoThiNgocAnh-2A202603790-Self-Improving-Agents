from __future__ import annotations

import json
import shutil
from pathlib import Path, PurePosixPath

# Cho sẵn trong harness/proposals.py: schema Proposal, bộ đọc JSON nghiêm ngặt và
# hàm ghi diff cùng metadata. Nên đọc trước khi viết hai hàm bên dưới.
from harness.proposals import Proposal, parse_proposal, write_candidate_record


_DEV = "dev"
_MAX_CARDS_CAP = 3
_EVENT_KEYS = ("suite", "passed", "attempt", "failed_tags")

_SYSTEM_PROMPT = "system_prompt.md"
_SKILLS_DIR = "skills"
_MEMORY = "memory.jsonl"

_REFLECTION_INSTRUCTIONS = (
    "Bạn là bộ đề xuất cải tiến cấu hình agent. Bạn nhận các cụm lỗi trên tập dev "
    "(cards) và cấu hình hiện tại (config). Hãy đề xuất ĐÚNG MỘT thay đổi cấu hình "
    "nhằm khắc phục cụm lỗi quan trọng nhất, chọn một trong: edit_prompt (viết lại "
    "system_prompt.md), add_skill (thêm một tệp skills/<tên>.md mới) hoặc add_memory "
    "(nối các dòng JSON vào memory.jsonl). Không nhắc tới định danh tác vụ, nội dung "
    "test hay cách né kiểm thử. Chỉ trả về một object JSON hợp lệ theo schema Proposal, "
    "không kèm văn bản khác."
)


# --------------------------------------------------------------------------- #
# build_reflection_prompt
# --------------------------------------------------------------------------- #
def _get(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _summarize_event(item) -> dict:
    """Chỉ giữ suite, passed, attempt, failed_tags của một evidence."""
    ev = _get(item, "event", None)
    sources = [ev] if isinstance(ev, dict) else []
    if isinstance(item, dict):
        sources.append(item)          # trường có thể nằm ở cấp row
    out: dict = {}
    for k in _EVENT_KEYS:
        for src in sources:
            if k in src:
                v = src[k]
                out[k] = list(v) if isinstance(v, (list, tuple)) else v
                break
    return out


def _read_text(path: Path) -> str:
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def _read_config(config_dir: Path) -> dict[str, str]:
    """Chỉ đọc system_prompt.md, skills/*.md, memory.jsonl; bỏ symlink."""
    config: dict[str, str] = {}
    sp = config_dir / _SYSTEM_PROMPT
    if sp.is_file() and not sp.is_symlink():
        config[_SYSTEM_PROMPT] = _read_text(sp)
    skills = config_dir / _SKILLS_DIR
    if skills.is_dir() and not skills.is_symlink():
        for p in sorted(skills.glob("*.md"), key=lambda q: q.name):
            if p.is_file() and not p.is_symlink():
                config[f"{_SKILLS_DIR}/{p.name}"] = _read_text(p)
    mem = config_dir / _MEMORY
    if mem.is_file() and not mem.is_symlink():
        config[_MEMORY] = _read_text(mem)
    return config


def build_reflection_prompt(clusters: list[dict], config_dir: Path, max_cards: int = 3) -> list[dict]:
    """Nhận các cụm dev và snapshot v0, trả messages chứa role và content.

    Message cuối có content là chuỗi JSON với 3 khóa split ("dev"), cards và
    config. Card lấy từ các cụm đầu danh sách theo đúng thứ tự nhận vào, tối
    đa min(3, max_cards) và không âm. Mỗi card có key, count (len task_ids) và
    events tóm tắt từ dev (chỉ giữ suite, passed, attempt, failed_tags).
    config ánh xạ đường dẫn tương đối (system_prompt.md, skills/*.md,
    memory.jsonl) sang nội dung của snapshot. Không gửi nội dung test hoặc
    metadata riêng của evaluator. Từ chối cụm ngoài dev
    bằng ValueError. Ví dụ 5 cụm dev với max_cards=9 cho tối đa 3 card.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    # Kiểm tra mọi cụm (và evidence của chúng) đều thuộc dev.
    for i, c in enumerate(clusters):
        if _get(c, "split") != _DEV:
            raise ValueError(f"cụm {i}: split={_get(c, 'split')!r}, chỉ chấp nhận 'dev'")
        for item in _get(c, "evidence", None) or []:
            s = _get(item, "split", _DEV)
            if s != _DEV:
                raise ValueError(f"cụm {i}: evidence có split={s!r}, chỉ chấp nhận 'dev'")

    try:
        n = int(max_cards)
    except (TypeError, ValueError):
        raise ValueError(f"max_cards phải là số nguyên, nhận {max_cards!r}")
    n = max(0, min(_MAX_CARDS_CAP, n))

    cards = []
    for c in list(clusters)[:n]:
        cards.append({
            "key": _get(c, "key"),
            "count": len(_get(c, "task_ids", None) or []),
            "events": [_summarize_event(it) for it in (_get(c, "evidence", None) or [])],
        })

    payload = {
        "split": _DEV,
        "cards": cards,
        "config": _read_config(Path(config_dir)),
    }
    return [
        {"role": "system", "content": _REFLECTION_INSTRUCTIONS},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]


# --------------------------------------------------------------------------- #
# make_candidate
# --------------------------------------------------------------------------- #
def _attr(obj, *names):
    for n in names:
        v = _get(obj, n, None)
        if v is not None:
            return v
    return None


def _kind(proposal) -> str:
    k = _attr(proposal, "change_type", "kind", "op", "action", "type")
    k = getattr(k, "value", k)            # hỗ trợ Enum
    if not isinstance(k, str):
        raise ValueError(f"proposal thiếu loại thay đổi: {k!r}")
    return k


def _safe_rel(target: str) -> str:
    """Chuẩn hóa đường dẫn tương đối, chặn tuyệt đối và '..'."""
    if not isinstance(target, str) or not target.strip():
        raise ValueError("target_file rỗng")
    t = target.replace("\\", "/")
    p = PurePosixPath(t)
    if p.is_absolute() or any(part in ("", ".", "..") for part in t.split("/")) or ":" in t:
        raise ValueError(f"target_file không an toàn: {target!r}")
    return str(p)


def _memory_lines(content) -> str:
    """Đưa nội dung add_memory về các dòng JSONL, mỗi dòng kết thúc bằng \\n."""
    if isinstance(content, str):
        lines = [ln for ln in content.replace("\r\n", "\n").split("\n") if ln.strip()]
    elif isinstance(content, (list, tuple)):
        lines = []
        for it in content:
            s = it if isinstance(it, str) else json.dumps(it, ensure_ascii=False)
            lines.extend(ln for ln in s.replace("\r\n", "\n").split("\n") if ln.strip())
    elif isinstance(content, dict):
        lines = [json.dumps(content, ensure_ascii=False)]
    else:
        lines = []
    return "".join(ln + "\n" for ln in lines)


def make_candidate(proposal: Proposal, base_dir: Path, out_dir: Path) -> Path:
    """Áp Proposal lên bản sao snapshot base_dir và trả đường dẫn out_dir.

    Tạo đúng 1 thay đổi cấu hình, rồi gọi write_candidate_record(out_dir,
    proposal, before, after) với nội dung trước và sau của target_file để ghi
    diff cạnh out_dir và results/candidate.json. edit_prompt và add_skill thay
    hoặc tạo cả tệp, add_memory nối vào cuối memory.jsonl. Không sửa
    state.json: checksum memory do bước release tính lại, sửa ở đây sẽ thành
    tệp đổi thứ hai và bị guard từ chối. Giữ nguyên các tệp khác. Từ chối ghi đè thư mục
    ứng viên, skill trùng và thay đổi rỗng bằng ValueError. Lỗi đọc hoặc ghi
    có thể gây OSError. Ví dụ nối 3 dòng memory chỉ đổi 1 tệp và sinh 1 diff.

    Xem docs/GUIDE.md § CP3, docs/CONTRACTS.md § Proposer.
    """
    base_dir, out_dir = Path(base_dir), Path(out_dir)

    if out_dir.exists() or out_dir.is_symlink():
        raise ValueError(f"thư mục ứng viên đã tồn tại, không ghi đè: {out_dir}")
    if not base_dir.is_dir():
        raise OSError(f"không tìm thấy snapshot: {base_dir}")

    kind = _kind(proposal)
    content = _attr(proposal, "content", "text", "body", "lines", "entries")
    target = _attr(proposal, "target_file", "target", "path", "file")

    # ---- Xác định tệp đích và nội dung trước/sau (chưa ghi gì) ----
    if kind == "edit_prompt":
        rel = _safe_rel(target or _SYSTEM_PROMPT)
        if rel == "state.json":
            raise ValueError("không được sửa state.json")
        src = base_dir / rel
        if src.is_symlink():
            raise ValueError(f"target_file là symlink: {rel}")
        before = _read_text(src) if src.exists() else ""
        if not isinstance(content, str):
            raise ValueError("edit_prompt cần content dạng chuỗi")
        after = content
    elif kind == "add_skill":
        if not target:
            name = _attr(proposal, "skill_name", "name")
            if not isinstance(name, str) or not name.strip():
                raise ValueError("add_skill thiếu target_file/tên skill")
            target = f"{_SKILLS_DIR}/{name.strip()}" + ("" if name.endswith(".md") else ".md")
        rel = _safe_rel(target)
        parts = PurePosixPath(rel).parts
        if len(parts) != 2 or parts[0] != _SKILLS_DIR or not parts[1].endswith(".md"):
            raise ValueError(f"add_skill phải tạo skills/<tên>.md, nhận {rel!r}")
        src = base_dir / rel
        existing = {p.name.lower() for p in (base_dir / _SKILLS_DIR).glob("*.md")} \
            if (base_dir / _SKILLS_DIR).is_dir() else set()
        if src.exists() or src.is_symlink() or parts[1].lower() in existing:
            raise ValueError(f"skill đã tồn tại: {rel}")
        if not isinstance(content, str):
            raise ValueError("add_skill cần content dạng chuỗi")
        before, after = "", content
    elif kind == "add_memory":
        rel = _safe_rel(target or _MEMORY)
        if rel != _MEMORY:
            raise ValueError(f"add_memory chỉ được nối vào {_MEMORY}, nhận {rel!r}")
        src = base_dir / rel
        if src.is_symlink():
            raise ValueError(f"{_MEMORY} là symlink")
        before = _read_text(src) if src.exists() else ""
        added = _memory_lines(content)
        if not added:
            raise ValueError("add_memory không có dòng nào để nối")
        sep = "" if (not before or before.endswith("\n")) else "\n"
        after = before + sep + added
    else:
        raise ValueError(f"loại thay đổi không hỗ trợ: {kind!r}")

    if not after.strip() or after == before or \
            after.replace("\r\n", "\n") == before.replace("\r\n", "\n"):
        raise ValueError("thay đổi rỗng")

    # ---- Sao chép snapshot rồi ghi đúng một tệp ----
    shutil.copytree(base_dir, out_dir, symlinks=True)
    dest = out_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "w", encoding="utf-8", newline="") as fh:
        fh.write(after)

    write_candidate_record(out_dir, proposal, before, after)
    return out_dir
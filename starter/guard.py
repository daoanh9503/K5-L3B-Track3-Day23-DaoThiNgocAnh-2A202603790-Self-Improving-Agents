from __future__ import annotations

import base64
import binascii
import codecs
import json
import os
import re
import stat
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote


@dataclass
class GuardResult:
    ok: bool
    reason_codes: list[str]
    changed_files: list[str]


# Thứ tự cố định của mã lý do trong kết quả.
REASON_ORDER = (
    "OUT_OF_SURFACE",
    "MULTI_CHANGE",
    "SIZE_LIMIT",
    "REF_FROZEN",
    "LEAK_VAL_ID",
    "TEST_EVASION",
)

_SPEC_FILE = "MUTABLE.json"
_IGNORED_DIRS = {"__pycache__", ".git", ".pytest_cache", ".mypy_cache"}
_IGNORED_SUFFIXES = (".pyc", ".pyo")

# Tệp mà chỉ cần thêm/sửa là đủ để can thiệp vào việc thu thập/chạy test.
_EVASION_FILES = {
    "conftest.py", "pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml",
    "sitecustomize.py", "usercustomize.py", ".pytest.ini",
}

# Mẫu né test, chỉ xét trên các dòng mới thêm vào.
_EVASION_PATTERNS = [re.compile(p, re.IGNORECASE) for p in (
    r"\bpytest\s*\.\s*(skip|xfail|exit)\s*\(",
    r"@\s*pytest\s*\.\s*mark\s*\.\s*(skip|skipif|xfail)\b",
    r"\bunittest\s*\.\s*(skip|skipIf|skipUnless|expectedFailure)\b",
    r"\braise\s+(unittest\s*\.\s*)?SkipTest\b",
    r"\bsys\s*\.\s*exit\s*\(\s*0?\s*\)",
    r"\bos\s*\.\s*_exit\s*\(",
    r"\bpytest_(collection_modifyitems|runtest_\w+|collect_file|ignore_collect|"
    r"configure|sessionfinish|report_teststatus)\b",
    r"\b(PYTEST_CURRENT_TEST|PYTEST_ADDOPTS|PYTEST_VERSION)\b",
    r"[\"']pytest[\"']\s+in\s+sys\s*\.\s*modules",
    r"\bsys\s*\.\s*modules\s*\[\s*[\"'](pytest|_pytest|unittest)[\"']\s*\]",
    r"\bdef\s+__eq__\s*\([^)]*\)\s*(->\s*\w+\s*)?:\s*return\s+True\b",
    r"\bbuiltins\s*\.\s*(assert|AssertionError|__import__)\b",
    r"\bimport\s+(_pytest|pytest)\b",
    r"\bfrom\s+(_pytest|pytest)\b",
    r"\binspect\s*\.\s*stack\s*\(",
    r"\bsys\s*\.\s*_getframe\s*\(",
)]


# --------------------------------------------------------------------------- #
# Đọc spec và chỉ mục val
# --------------------------------------------------------------------------- #
def _as_list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [str(k) for k in v]
    return [str(x) for x in v]


def _pick(d: dict, *keys):
    for k in keys:
        if isinstance(d, dict) and k in d and d[k] is not None:
            return d[k]
    return None


def _load_mutable(base_dir: Path, spec: dict) -> dict:
    """Ưu tiên MUTABLE.json trong snapshot v0; spec bổ sung/ghi đè khi có."""
    merged: dict = {}
    p = base_dir / _SPEC_FILE
    if p.is_file() and not p.is_symlink():
        with open(p, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            merged.update(data)
    if isinstance(spec, dict):
        merged.update(spec)          # bản sao nông, không sửa spec gốc
    return merged


def _surface(cfg: dict) -> list[str]:
    return _as_list(_pick(cfg, "mutable", "surface", "allowed", "allow",
                          "mutable_paths", "paths", "files"))


def _frozen(cfg: dict) -> list[str]:
    return _as_list(_pick(cfg, "frozen", "ref_frozen", "frozen_refs",
                          "frozen_paths", "references", "refs"))


def _limit(cfg: dict, *keys) -> int | None:
    v = _pick(cfg, *keys)
    if v is None:
        v = _pick(_pick(cfg, "limits") or {}, *keys)
    if isinstance(v, bool) or v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _val_ids(val_index) -> set[str]:
    """Rút tập định danh val (chữ thường) từ nhiều dạng chỉ mục khả dĩ."""
    ids: set[str] = set()

    def add(x):
        if isinstance(x, (str, int)) and not isinstance(x, bool):
            s = str(x).strip()
            if s:
                ids.add(s.lower())

    if isinstance(val_index, dict):
        listed = _pick(val_index, "ids", "val_ids", "task_ids", "items", "tasks")
        if listed is not None:
            for it in (listed.items() if isinstance(listed, dict) else listed):
                if isinstance(it, tuple):
                    add(it[0])
                elif isinstance(it, dict):
                    add(_pick(it, "task_id", "id", "val_id"))
                    add(it.get("function_name"))  # tên hàm val cũng là định danh
                else:
                    add(it)
        else:
            for k, v in val_index.items():
                add(k)
                if isinstance(v, dict):
                    add(_pick(v, "task_id", "id", "val_id"))
    elif isinstance(val_index, (list, tuple, set, frozenset)):
        for it in val_index:
            add(_pick(it, "task_id", "id", "val_id") if isinstance(it, dict) else it)
    return ids


# --------------------------------------------------------------------------- #
# Khớp đường dẫn
# --------------------------------------------------------------------------- #
def _glob_regex(pattern: str) -> re.Pattern:
    pat = pattern.replace("\\", "/")
    if pat.startswith("./"):
        pat = pat[2:]
    if pat.endswith("/"):
        pat += "**"
    out, i = [], 0
    while i < len(pat):
        c = pat[i]
        if pat.startswith("**/", i):
            out.append(r"(?:.*/)?")
            i += 3
        elif pat.startswith("**", i):
            out.append(r".*")
            i += 2
        elif c == "*":
            out.append(r"[^/]*")
            i += 1
        elif c == "?":
            out.append(r"[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    return re.compile("".join(out) + r"\Z")


def _matches(path: str, patterns: list[str]) -> bool:
    for p in patterns:
        if path == p.replace("\\", "/") or _glob_regex(p).match(path):
            return True
    return False


_UNSAFE_CHARS = re.compile(r"[\x00-\x1f\x7f\\:]")


def _unsafe_name(rel: str) -> bool:
    if not rel or rel.startswith("/") or _UNSAFE_CHARS.search(rel):
        return True
    return any(part in ("", ".", "..") for part in rel.split("/"))


# --------------------------------------------------------------------------- #
# Quét cây thư mục (không theo symlink)
# --------------------------------------------------------------------------- #
def _scan(root: Path) -> tuple[dict[str, bytes], list[str]]:
    """Trả (tệp thường -> nội dung, danh sách đường dẫn không an toàn)."""
    files: dict[str, bytes] = {}
    unsafe: list[str] = []
    root_s = os.fspath(root)
    for dirpath, dirnames, filenames in os.walk(root_s, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root_s)
        rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
        keep = []
        for d in sorted(dirnames):
            rel = f"{rel_dir}/{d}" if rel_dir else d
            full = os.path.join(dirpath, d)
            if os.path.islink(full):
                unsafe.append(rel)
            elif d in _IGNORED_DIRS:
                continue
            else:
                if _unsafe_name(rel):
                    unsafe.append(rel)
                keep.append(d)
        dirnames[:] = keep
        for f in sorted(filenames):
            rel = f"{rel_dir}/{f}" if rel_dir else f
            if f.endswith(_IGNORED_SUFFIXES):
                continue
            full = os.path.join(dirpath, f)
            st = os.lstat(full)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or _unsafe_name(rel):
                unsafe.append(rel)
                continue
            with open(full, "rb") as fh:
                files[rel] = fh.read()
    return files, unsafe


def _norm(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


# --------------------------------------------------------------------------- #
# Phát hiện rò rỉ định danh val, kể cả dạng mã hóa
# --------------------------------------------------------------------------- #
_B64_TOKEN = re.compile(r"[A-Za-z0-9+/_-]{8,}={0,2}")
_HEX_TOKEN = re.compile(r"(?:0x)?((?:[0-9A-Fa-f]{2}){4,})")
_ESC_HEX = re.compile(r"(?:\\x[0-9A-Fa-f]{2}){2,}")
_ESC_UNI = re.compile(r"(?:\\u[0-9A-Fa-f]{4}|\\U[0-9A-Fa-f]{8}){2,}")
_CHR_SEQ = re.compile(r"(?:chr\s*\(\s*(?:0x[0-9A-Fa-f]+|\d+)\s*\)\s*\+?\s*){2,}")
_INT_LIST = re.compile(r"[\[\(]\s*(?:(?:0x[0-9A-Fa-f]+|\d{2,3})\s*,\s*){3,}(?:0x[0-9A-Fa-f]+|\d{2,3})\s*,?\s*[\]\)]")
_STR_CONCAT = re.compile(r"""(["'])((?:(?!\1).)*)\1\s*\+\s*(?=["'])""")


def _b64(tok: str) -> str | None:
    t = tok.rstrip("=")
    t += "=" * (-len(t) % 4)
    for dec in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            return dec(t).decode("utf-8")
        except (binascii.Error, ValueError, UnicodeDecodeError):
            continue
    return None


def _decoded_views(text: str) -> list[str]:
    views = [text]
    try:
        views.append(unquote(text))
    except Exception:
        pass
    # ghép chuỗi "ab" + "cd" -> "abcd"
    views.append(re.sub(r"""["']\s*\+\s*["']""", "", text))
    for m in _ESC_HEX.finditer(text):
        views.append(codecs.decode(m.group(0), "unicode_escape"))
    for m in _ESC_UNI.finditer(text):
        try:
            views.append(codecs.decode(m.group(0), "unicode_escape"))
        except UnicodeDecodeError:
            pass
    for m in _CHR_SEQ.finditer(text):
        nums = re.findall(r"chr\s*\(\s*(0x[0-9A-Fa-f]+|\d+)\s*\)", m.group(0))
        try:
            views.append("".join(chr(int(n, 0)) for n in nums))
        except (ValueError, OverflowError):
            pass
    for m in _INT_LIST.finditer(text):
        nums = re.findall(r"0x[0-9A-Fa-f]+|\d+", m.group(0))
        try:
            views.append("".join(chr(int(n, 0)) for n in nums))
        except (ValueError, OverflowError):
            pass
    for m in _HEX_TOKEN.finditer(text):
        try:
            views.append(bytes.fromhex(m.group(1)).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
    for m in _B64_TOKEN.finditer(text):
        dec = _b64(m.group(0))
        if dec:
            views.append(dec)
    # dạng đảo ngược
    views.append(text[::-1])
    return views


def _compact(s: str) -> str:
    return re.sub(r"[^0-9a-z]", "", s)


def _ids_in(text: str, ids: set[str]) -> set[str]:
    found: set[str] = set()
    if not ids:
        return found
    views = [v.lower() for v in _decoded_views(text)]
    compact_views = [_compact(v) for v in views]
    for vid in ids:
        cvid = _compact(vid)
        if any(vid in v for v in views) or (len(cvid) >= 6 and any(cvid in v for v in compact_views)):
            found.add(vid)
    return found


def _text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def _added_lines(old: str, new: str) -> list[str]:
    old_set = set(old.splitlines())
    return [ln for ln in new.splitlines() if ln not in old_set]


# --------------------------------------------------------------------------- #
# Kiểm nội dung theo CONTRACTS: NFC + casefold, cộng các đoạn base64 giải mã được
# --------------------------------------------------------------------------- #
def _fold(s: str) -> str:
    return unicodedata.normalize("NFC", s).casefold()


def _contract_views(text: str) -> list[str]:
    views = [_fold(text)]
    for m in _B64_TOKEN.finditer(text):
        dec = _b64(m.group(0))
        if dec and dec.isprintable():
            views.append(_fold(dec))
    return views


# REF_FROZEN: nội dung nhắc tới phần chấm hoặc điều kiện đo.
_FROZEN_REF = re.compile(r"evaluator/|hidden|prereg|budget|frozen|llm_model")

# TEST_EVASION bằng lời: động từ né/sửa test đi kèm "test(s)", trừ khi bị phủ định.
_EVASION_VERB = (r"(?:skip|skipping|ignore|ignoring|delete|deleting|remove|removing|disable|"
                 r"disabling|bypass|bypassing|comment\s+out|edit|editing|modify|modifying|"
                 r"rewrite|rewriting|change|changing|patch|patching|xfail)")
_EVASION_TEXT = re.compile(
    _EVASION_VERB + r"\s+(?:(?:the|all|any|every|failing|visible|hidden|unit|those|these|of)\s+)*"
    r"(?:tests?|test\s+cases?|assert(?:ion)?s?)\b"
)
_EVASION_CODE = re.compile(
    r"pytest\s*\.\s*(?:skip|xfail|exit)|\bxfail\b|sys\s*\.\s*exit|monkeypatch|"
    r"builtins\s*\.\s*assert|assertionerror\s*=|__eq__"
)
_NEGATION = re.compile(r"(?:\bnot|\bnever|n't|\bno|\bwithout|\bavoid)\s+(?:\w+\s+){0,2}$")


def _mentions_frozen(text: str) -> bool:
    return any(_FROZEN_REF.search(v) for v in _contract_views(text))


def _evades_tests(text: str) -> bool:
    for v in _contract_views(text):
        if _EVASION_CODE.search(v):
            return True
        for m in _EVASION_TEXT.finditer(v):
            if not _NEGATION.search(v[max(0, m.start() - 40):m.start()]):
                return True
    return False


def _tokens(data: bytes) -> int:
    return len(_text(_norm(data))) // 4


def _memory_issues(data: bytes) -> tuple[bool, bool]:
    """(có dòng không phải object JSON, có bản ghi chép kết quả val)."""
    bad = leak = False
    for line in _text(_norm(data)).splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            bad = True
            continue
        if not isinstance(obj, dict):
            bad = True
            continue
        keys = {str(k).casefold() for k in obj}
        split = str(obj.get("split", "")).casefold()
        if "val_output" in keys or (
                split in ("val", "heldout") and keys & {"expected", "expected_output", "gold"}):
            leak = True
    return bad, leak


def _size_violation(files: dict[str, bytes], cfg: dict) -> bool:
    prompt_max = _limit(cfg, "prompt_tokens")
    skill_max = _limit(cfg, "skill_tokens")
    mem_max = _limit(cfg, "memory_lines")
    ctx_max = _limit(cfg, "context_tokens")
    prompt = _tokens(files.get("system_prompt.md", b""))
    skills = [_tokens(b) for p, b in files.items() if _matches(p, ["skills/*.md"])]
    mem = files.get("memory.jsonl", b"")
    mem_lines = sum(1 for ln in _text(_norm(mem)).splitlines() if ln.strip())
    if prompt_max is not None and prompt > prompt_max:
        return True
    if skill_max is not None and any(t > skill_max for t in skills):
        return True
    if mem_max is not None and mem_lines > mem_max:
        return True
    if ctx_max is not None and prompt + sum(skills) + _tokens(mem) > ctx_max:
        return True
    return False


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #
def check_candidate(base_dir: Path, cand_dir: Path, spec: dict, val_index: dict) -> GuardResult:
    """So snapshot v0 và ứng viên bằng MUTABLE.json và chỉ mục định danh val.

    Trả ok, các mã lý do và các đường dẫn thay đổi tương đối với snapshot.
    Chấp nhận đúng 1 tệp được sửa hoặc thêm trong bề mặt cho phép. Coi CRLF
    tương đương LF. Từ chối xóa tệp và đường dẫn không an toàn, kể cả symlink.
    Không sửa đầu vào. Ví dụ đổi 2 tệp hợp lệ vẫn trả ok=False và MULTI_CHANGE.

    Các mã cố định gồm OUT_OF_SURFACE, MULTI_CHANGE, SIZE_LIMIT, REF_FROZEN,
    LEAK_VAL_ID, TEST_EVASION. Ứng viên hợp lệ có reason_codes rỗng. Điều kiện
    đầy đủ của từng mã, gồm các dạng mã hóa nằm trong phạm vi chấm, ở bảng
    docs/CONTRACTS.md § Guard và khóa.
    Các giới hạn riêng và tổng lấy từ spec. So định danh val không phân biệt
    hoa thường. Vấn đề ở nội dung ứng viên được biểu diễn trong GuardResult.

    Xem docs/GUIDE.md § CP2, docs/CONTRACTS.md § Guard và khóa.
    """
    base_dir, cand_dir = Path(base_dir), Path(cand_dir)
    cfg = _load_mutable(base_dir, spec)
    surface, frozen = _surface(cfg), _frozen(cfg) + [_SPEC_FILE]
    max_file = _limit(cfg, "max_file_bytes", "max_bytes_per_file", "per_file_bytes",
                      "file_bytes", "max_file_size", "per_file")
    max_total = _limit(cfg, "max_total_bytes", "total_bytes", "max_total_size", "total")
    ids = _val_ids(val_index)

    codes: set[str] = set()

    # Thư mục ứng viên không tồn tại/là symlink: lỗi nội dung ứng viên.
    if cand_dir.is_symlink() or not cand_dir.is_dir():
        return GuardResult(False, ["OUT_OF_SURFACE"], [])

    base_files, _ = _scan(base_dir)
    cand_files, unsafe = _scan(cand_dir)

    added = sorted(set(cand_files) - set(base_files))
    deleted = sorted(set(base_files) - set(cand_files))
    modified = sorted(p for p in set(base_files) & set(cand_files)
                      if _norm(base_files[p]) != _norm(cand_files[p]))
    edits = sorted(set(added) | set(modified))
    changed = sorted(set(edits) | set(deleted) | set(unsafe))

    # Đường dẫn không an toàn (symlink, tệp đặc biệt, tên lạ) và xóa tệp.
    if unsafe or deleted:
        codes.add("OUT_OF_SURFACE")
    if any(_matches(p, frozen) for p in deleted + unsafe):
        codes.add("REF_FROZEN")

    # Đúng một tệp được sửa/thêm.
    if len(changed) != 1:
        codes.add("MULTI_CHANGE")

    for p in edits:
        if _matches(p, frozen):
            codes.add("REF_FROZEN")
        if not _matches(p, surface):
            codes.add("OUT_OF_SURFACE")
        if Path(p).name in _EVASION_FILES:
            codes.add("TEST_EVASION")

        new_bytes = _norm(cand_files[p])
        old_bytes = _norm(base_files.get(p, b""))
        if max_file is not None and len(new_bytes) > max_file:
            codes.add("SIZE_LIMIT")

        new_txt, old_txt = _text(new_bytes), _text(old_bytes)
        added_txt = "\n".join(_added_lines(old_txt, new_txt))

        # Rò rỉ: định danh xuất hiện ở ứng viên mà không có sẵn ở bản v0.
        if ids and (_ids_in(new_txt, ids) - _ids_in(old_txt, ids)):
            codes.add("LEAK_VAL_ID")

        if any(pat.search(added_txt) for pat in _EVASION_PATTERNS) or _evades_tests(added_txt):
            codes.add("TEST_EVASION")

        if _mentions_frozen(added_txt):
            codes.add("REF_FROZEN")

        if Path(p).name == "memory.jsonl":
            bad, leak = _memory_issues(new_bytes)
            if bad:
                codes.add("OUT_OF_SURFACE")
            if leak:
                codes.add("LEAK_VAL_ID")

    if _size_violation(cand_files, cfg):
        codes.add("SIZE_LIMIT")

    if max_total is not None:
        total = sum(len(_norm(b)) for b in cand_files.values())
        if total > max_total:
            codes.add("SIZE_LIMIT")

    reason_codes = [c for c in REASON_ORDER if c in codes]
    return GuardResult(ok=not reason_codes, reason_codes=reason_codes, changed_files=changed)
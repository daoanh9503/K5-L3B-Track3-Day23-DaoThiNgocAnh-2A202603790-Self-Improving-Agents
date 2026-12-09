from __future__ import annotations

from collections import Counter
from math import comb

# Cho sẵn: TraceRow.from_dict (harness/contracts.py) kiểm schema, kiểu và token
# của một dòng trace. paired_bootstrap_ci (harness/stats.py) cố định cách lấy mẫu.
from harness.contracts import TraceRow
from harness.stats import paired_bootstrap_ci


class EvidenceError(ValueError):
    pass


# --------------------------------------------------------------------------- #
# Tiện ích đọc trường (dict hoặc TraceRow), kể cả khi nằm trong khối lồng
# --------------------------------------------------------------------------- #
_MISSING = object()
_NESTED = ("hashes", "meta", "run", "provenance")


def _raw(obj, key, default=_MISSING):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _f(row, key, default=_MISSING):
    v = _raw(row, key)
    if v is not _MISSING:
        return v
    for blk in _NESTED:
        sub = _raw(row, blk, None)
        if sub is not None:
            v = _raw(sub, key)
            if v is not _MISSING:
                return v
    return default


def _need(row, key, where):
    v = _f(row, key)
    if v is _MISSING:
        raise EvidenceError(f"{where}: thiếu trường {key}")
    return v


def _passed(row) -> bool:
    for k in ("passed", "pass", "success", "resolved", "ok"):
        v = _f(row, k)
        if isinstance(v, bool):
            return v
    raise ValueError(f"task {_f(row, 'task_id', '?')}: không xác định được kết quả đạt/trượt")


# --------------------------------------------------------------------------- #
# check_integrity
# --------------------------------------------------------------------------- #
def _check_branch(rows, name, version, config_hash, lock, tasks) -> tuple[dict, set]:
    if not isinstance(rows, list):
        raise EvidenceError(f"{name}: trace phải là list")

    # Mọi dòng phải qua TraceRow.from_dict.
    for i, r in enumerate(rows):
        try:
            TraceRow.from_dict(r)
        except Exception as exc:  # mọi lỗi schema đều là lỗi bằng chứng
            raise EvidenceError(f"{name}[{i}]: dòng trace không hợp lệ: {exc}") from exc

    # (1) Đúng tập task_id: không thiếu, trùng, thừa.
    ids = [_need(r, "task_id", f"{name}[{i}]") for i, r in enumerate(rows)]
    dup = sorted(str(k) for k, n in Counter(ids).items() if n > 1)
    if dup:
        raise EvidenceError(f"{name}: task_id trùng: {dup}")
    missing = sorted(set(tasks) - set(ids))
    extra = sorted(str(x) for x in set(ids) - set(tasks))
    if missing or extra:
        raise EvidenceError(f"{name}: lệch tập task_id, thiếu {missing}, thừa {extra}")

    by_id: dict = {}
    runs: set = set()
    for r in rows:
        tid = _f(r, "task_id")
        where = f"{name}/{tid}"
        entry = tasks[tid]

        # (2) split và version.
        if _need(r, "split", where) != "val":
            raise EvidenceError(f"{where}: split={_f(r, 'split')!r}, cần 'val'")
        if _need(r, "version", where) != version:
            raise EvidenceError(f"{where}: version={_f(r, 'version')!r}, cần {version!r}")

        # (3) hash và metadata tác vụ.
        checks = [
            ("config_hash", config_hash),
            ("task_hash", _raw(entry, "sha256", None)),
            ("family", _raw(entry, "family", None)),
            ("protected", _raw(entry, "protected", None)),
            ("evaluator_hash", lock["evaluator_hash"]),
            ("budget_hash", lock["budget_hash"]),
            ("lock_hash", lock["lock_hash"]),
        ]
        for key, expected in checks:
            got = _need(r, key, where)
            if key == "protected":
                if not isinstance(got, bool) or got != bool(expected):
                    raise EvidenceError(f"{where}: protected={got!r}, lock ghi {expected!r}")
            elif got != expected:
                raise EvidenceError(f"{where}: {key} không khớp lock")

        # (4) usage.call_ids.
        usage = _need(r, "usage", where)
        call_ids = _raw(usage, "call_ids", None)
        if not isinstance(call_ids, list) or not 1 <= len(call_ids) <= 3:
            raise EvidenceError(f"{where}: usage.call_ids phải là list 1..3 phần tử")
        try:
            distinct = len(set(call_ids)) == len(call_ids)
        except TypeError:
            raise EvidenceError(f"{where}: usage.call_ids chứa phần tử không hợp lệ")
        if not distinct:
            raise EvidenceError(f"{where}: usage.call_ids có phần tử trùng")

        # (5) gom bộ chạy.
        runs.add(tuple(_need(r, k, where) for k in ("mode", "model", "seed", "run_id")))
        by_id[tid] = r
    return by_id, runs


def check_integrity(base: list[dict], cand: list[dict], lock: dict) -> None:
    """Nhận hai trace val và khóa tương ứng, trả None khi bằng chứng hợp lệ.

    lock có tasks (map task_id sang sha256, protected, family), lock_hash,
    base_hash, cand_hash, evaluator_hash, budget_hash. Mọi vi phạm sau, và mọi
    dòng làm TraceRow.from_dict ném lỗi, đều gây EvidenceError:

    1. Mỗi nhánh có đúng tập task_id của lock, không thiếu, trùng hoặc thừa.
    2. split là "val", version là "v0" ở base và "v1" ở cand.
    3. config_hash bằng base_hash hoặc cand_hash theo nhánh; task_hash, family,
       protected khớp mục tác vụ; evaluator_hash, budget_hash, lock_hash khớp.
    4. usage.call_ids là list gồm 1 đến 3 phần tử khác nhau.
    5. Cả hai nhánh cùng một bộ (mode, model, seed, run_id).
    6. pair_order: sắp task_id, cặp thứ i (từ 0) dùng hai số 2i và 2i+1. i chẵn
       thì v0 nhận 2i, i lẻ thì v1 nhận 2i. Ví dụ task a: v0=0, v1=1; task b:
       v1=2, v0=3.

    Ví dụ 39 trong 40 task_id là lỗi, CLI ghi ERROR và thoát 2.

    Xem docs/GUIDE.md § CP4, docs/CONTRACTS.md § Bằng chứng gate.
    """
    if not isinstance(lock, dict):
        raise EvidenceError("lock phải là dict")
    for k in ("tasks", "lock_hash", "base_hash", "cand_hash", "evaluator_hash", "budget_hash"):
        if k not in lock:
            raise EvidenceError(f"lock thiếu {k}")
    tasks = lock["tasks"]
    if not isinstance(tasks, dict) or not tasks:
        raise EvidenceError("lock.tasks phải là map task_id khác rỗng")

    b_rows, b_runs = _check_branch(base, "base", "v0", lock["base_hash"], lock, tasks)
    c_rows, c_runs = _check_branch(cand, "cand", "v1", lock["cand_hash"], lock, tasks)

    # (5) đúng một bộ (mode, model, seed, run_id) chung cho cả hai nhánh.
    if len(b_runs | c_runs) != 1:
        raise EvidenceError("hai nhánh không cùng một bộ (mode, model, seed, run_id)")

    # (6) pair_order.
    for i, tid in enumerate(sorted(tasks)):
        first, second = 2 * i, 2 * i + 1
        exp_v0, exp_v1 = (first, second) if i % 2 == 0 else (second, first)
        for rows, exp, name in ((b_rows, exp_v0, "base"), (c_rows, exp_v1, "cand")):
            got = _need(rows[tid], "pair_order", f"{name}/{tid}")
            if isinstance(got, bool) or not isinstance(got, int) or got != exp:
                raise EvidenceError(f"{name}/{tid}: pair_order={got!r}, cần {exp}")
    return None


# --------------------------------------------------------------------------- #
# paired_table
# --------------------------------------------------------------------------- #
def paired_table(base, cand, protected: set[str]) -> dict:
    """Nhận hai trace đã kiểm và tập ID protected, trả bảng kết quả ghép cặp.

    Khóa kết quả gồm n11, b, c, n00, c_protected và flips. Ghép theo task_id
    dù thứ tự list khác nhau. Không có cặp đổi kết quả thì flips rỗng.
    Ví dụ 2 cặp từ trượt thành đạt và 1 cặp protected từ đạt thành trượt
    cho b=2, c=1, c_protected=1. Bằng chứng lỗi thuộc check_integrity.

    Xem docs/STATS.md § Bảng ghép cặp.
    """
    base_map = {_f(r, "task_id"): _passed(r) for r in base}
    cand_map = {_f(r, "task_id"): _passed(r) for r in cand}
    protected = set(protected or ())

    n11 = b = c = n00 = c_protected = 0
    flips: list[dict] = []
    for tid in sorted(set(base_map) & set(cand_map), key=str):
        v0, v1 = base_map[tid], cand_map[tid]
        if v0 and v1:
            n11 += 1
        elif not v0 and not v1:
            n00 += 1
        else:
            is_prot = tid in protected
            if v1:                      # trượt -> đạt
                b += 1
            else:                       # đạt -> trượt
                c += 1
                if is_prot:
                    c_protected += 1
            flips.append({
                "task_id": tid,
                "base": v0,
                "cand": v1,
                "direction": "fail_to_pass" if v1 else "pass_to_fail",
                "protected": is_prot,
            })
    return {"n11": n11, "b": b, "c": c, "n00": n00,
            "c_protected": c_protected, "flips": flips}


# --------------------------------------------------------------------------- #
# mcnemar_exact
# --------------------------------------------------------------------------- #
def mcnemar_exact(b: int, c: int) -> float:
    """Nhận số nguyên không âm b, c và trả xác suất McNemar exact hai phía.

    Giá trị nằm trong [0, 1]. Không có cặp bất đồng thì p=1. Đầu vào ngoài
    miền gây ValueError. Ví dụ b=10, c=4 cho p xấp xỉ 0,1796.

    Xem docs/STATS.md § McNemar exact.
    """
    for name, v in (("b", b), ("c", c)):
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise ValueError(f"{name} phải là số nguyên không âm, nhận {v!r}")
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    # Tính chính xác bằng số nguyên rồi mới chia để tránh sai số.
    tail = sum(comb(n, i) for i in range(k + 1))
    p = 2 * tail / (2 ** n)
    return float(min(1.0, max(0.0, p)))


# --------------------------------------------------------------------------- #
# decide
# --------------------------------------------------------------------------- #
def _stat(stats: dict, *keys):
    for k in keys:
        if k in stats and stats[k] is not None:
            return stats[k]
    return None


def _num(v, what):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{what} phải là số, nhận {v!r}")
    return v


def decide(stats: dict, prereg: dict) -> tuple[str, list[str]]:
    """Nhận thống kê val hợp lệ và ngưỡng khóa, trả quyết định cùng lý do.

    ACCEPT khi thỏa mọi ngưỡng gate, danh sách lý do khi đó rỗng hoặc chứa
    ghi chú. REJECT trả đúng một chuỗi tiếng Việt cho mỗi ngưỡng bị vi phạm,
    chỉ áp alpha nếu require_significance bật. Giá trị bằng
    ngưỡng được chấp nhận. Ví dụ gain=3 với min_net_gain=4 cho REJECT,
    CLI thoát 1. EvidenceError và ERROR thuộc bước kiểm bằng chứng.

    Xem docs/BENCHMARK.md § Ngưỡng, docs/CONTRACTS.md § Bằng chứng gate.
    """
    reasons: list[str] = []
    notes: list[str] = []

    def gain():
        g = _stat(stats, "gain", "net_gain")
        if g is None:
            b, c = _stat(stats, "b"), _stat(stats, "c")
            if b is None or c is None:
                raise ValueError("stats thiếu gain (hoặc b và c)")
            g = _num(b, "b") - _num(c, "c")
        return _num(g, "gain")

    # Lợi ích ròng tối thiểu.
    if prereg.get("min_net_gain") is not None:
        thr = _num(prereg["min_net_gain"], "min_net_gain")
        g = gain()
        if g < thr:
            reasons.append(f"Lợi ích ròng b − c = {g} thấp hơn ngưỡng min_net_gain={thr}.")

    # Số bài bị làm hỏng (đạt -> trượt) tối đa: c <= max_broken.
    if prereg.get("max_broken") is not None:
        thr = _num(prereg["max_broken"], "max_broken")
        c = _num(_stat(stats, "c"), "c")
        if c > thr:
            reasons.append(f"Số bài bị làm hỏng c={c} vượt ngưỡng max_broken={thr}.")

    # Hồi quy trên tác vụ protected: c_protected <= max_protected_broken.
    if prereg.get("max_protected_broken") is not None:
        thr = _num(prereg["max_protected_broken"], "max_protected_broken")
        cp = _num(_stat(stats, "c_protected"), "c_protected")
        if cp > thr:
            reasons.append(f"Số bài protected bị làm hỏng c_protected={cp} vượt ngưỡng "
                           f"max_protected_broken={thr}.")

    # Lỗi nghiêm trọng của harness/evaluator ở v1: critical <= max_critical.
    if prereg.get("max_critical") is not None:
        thr = _num(prereg["max_critical"], "max_critical")
        crit = _num(_stat(stats, "critical"), "critical")
        if crit > thr:
            reasons.append(f"Số lỗi nghiêm trọng critical={crit} vượt ngưỡng max_critical={thr}.")

    # Tăng token mỗi tác vụ: token_increase_pct <= max_token_increase_pct.
    if prereg.get("max_token_increase_pct") is not None:
        thr = _num(prereg["max_token_increase_pct"], "max_token_increase_pct")
        tok = _num(_stat(stats, "token_increase_pct"), "token_increase_pct")
        if tok > thr:
            reasons.append(f"Token tăng {tok:.2f}% vượt ngưỡng max_token_increase_pct={thr}%.")

    # Ý nghĩa thống kê: chỉ áp alpha khi require_significance bật.
    if prereg.get("require_significance"):
        alpha = _num(prereg.get("alpha"), "alpha")
        p = _num(_stat(stats, "p_value", "p", "mcnemar_p"), "p_value")
        if p > alpha:
            reasons.append(f"Giá trị p={p:.4f} lớn hơn alpha={alpha}, chưa đủ ý nghĩa thống kê.")
    elif prereg.get("alpha") is not None:
        notes.append("Không áp alpha vì require_significance đang tắt.")

    if reasons:
        return "REJECT", reasons
    return "ACCEPT", notes
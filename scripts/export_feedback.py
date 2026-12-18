"""Extract match feedback (kept/deleted/collapsed, ratings, notes) from HTML reports or Sonetto .rpkg archives.

Usage:
    python scripts/export_feedback.py --input path/to/file.rpkg --out feedback.json
    python scripts/export_feedback.py --input path/to/file.rpkg --date 2026-12-18 --with-ohlcv --out feedback_1218.json
    python scripts/export_feedback.py --input reports/us --out feedback_us.json
"""
from __future__ import annotations

import argparse
import datetime
import json
from pathlib import Path
import zipfile


def extract_data_from_html(html_text: str) -> dict | None:
    """Extract the `const DATA = {...}` JSON payload embedded in a report HTML."""
    marker = "const DATA = "
    start = html_text.find(marker)
    if start == -1:
        return None
    i = start + len(marker)
    depth = 0
    in_str = False
    str_ch = ""
    esc = False
    n = len(html_text)
    while i < n:
        c = html_text[i]
        if esc:
            esc = False
            i += 1
            continue
        if in_str and c == "\\":
            esc = True
            i += 1
            continue
        if not in_str and c in ('"', "'"):
            in_str = True
            str_ch = c
            i += 1
            continue
        if in_str and c == str_ch:
            in_str = False
            i += 1
            continue
        if not in_str:
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    break
        i += 1
    if depth != 0:
        return None
    raw = html_text[start + len(marker) : i + 1].replace("<\\/", "</")
    return json.loads(raw)


def match_feedback_key(m: dict) -> str:
    return f"{m.get('code', '')}|{m.get('highlight_start', '')}|{m.get('highlight_end', '')}|{m.get('length', '')}"


def _slice_ohlcv(ohlcv: dict | None, hl_start: str, hl_end: str, pre_bars: int = 60) -> dict | None:
    if not ohlcv:
        return None
    keys = sorted(ohlcv.keys())
    if not keys:
        return {}
    s_idx = keys.index(hl_start) if hl_start in ohlcv else 0
    e_idx = keys.index(hl_end) if hl_end in ohlcv else len(keys) - 1
    lo = max(0, s_idx - pre_bars)
    hi = min(len(keys), e_idx + 1)
    return {k: ohlcv[k] for k in keys[lo:hi]}


def _timing_hint(report_date: str | None, deleted_at: str | None, reason: str | None) -> str | None:
    if reason != "not_similar" or not report_date or not deleted_at:
        return None
    try:
        r_dt = datetime.date.fromisoformat(str(report_date)[:10])
        d_dt = datetime.date.fromisoformat(str(deleted_at)[:10])
        if (d_dt - r_dt).days > 1:
            return "delayed_delete_check"
    except ValueError:
        return None
    return None


def extract_report_record(
    data: dict,
    *,
    filename: str = "",
    report_date: str | None = None,
    edits: dict | None = None,
    with_ohlcv: bool = False,
) -> dict:
    """Merge HTML DATA.feedback + DATA.matches + Sonetto catalog edits into one canonical record."""
    edits = edits or {}
    deleted_indices = set(int(i) for i in (edits.get("deletedMatchIndices") or []))
    delete_reasons = edits.get("deleteReasons") or {}
    deleted_at_map = edits.get("deletedAt") or {}
    ratings_map = edits.get("matchRatings") or {}
    rated_at_map = edits.get("matchRatedAt") or {}
    notes_map = edits.get("matchNotes") or {}
    noted_at_map = edits.get("matchNotedAt") or {}
    cls_map = edits.get("matchClassifications") or {}

    fb = data.get("feedback") if isinstance(data.get("feedback"), dict) else {}
    items: dict[str, dict] = {
        k: dict(v) for k, v in (fb.get("items") or {}).items() if isinstance(v, dict)
    }

    matches = data.get("matches") or []
    ohlcv_by_key: dict[str, dict | None] = {}
    for idx, m in enumerate(matches):
        key = match_feedback_key(m)
        if with_ohlcv:
            ohlcv_by_key[key] = _slice_ohlcv(
                m.get("ohlcv"), m.get("highlight_start", ""), m.get("highlight_end", "")
            )
        existing = items.get(key, {})
        is_del = idx in deleted_indices
        del_reason = (
            delete_reasons.get(idx) or delete_reasons.get(str(idx)) or "not_similar"
            if is_del
            else existing.get("delete_reason")
        )
        del_at = (
            deleted_at_map.get(idx) or deleted_at_map.get(str(idx))
            if is_del
            else existing.get("deleted_at")
        )
        rating = ratings_map.get(idx, ratings_map.get(str(idx), existing.get("rating")))
        rated_at = (
            rated_at_map.get(idx, rated_at_map.get(str(idx), existing.get("rated_at")))
            if rating
            else None
        )
        note = notes_map.get(idx, notes_map.get(str(idx), existing.get("note", "")))
        noted_at = (
            noted_at_map.get(idx, noted_at_map.get(str(idx), existing.get("noted_at")))
            if note
            else None
        )
        expectation = cls_map.get(idx, cls_map.get(str(idx), existing.get("expectation")))

        status = "deleted" if is_del else existing.get("status", "kept")
        if status == "kept":
            del_reason = None
            del_at = None

        items[key] = {
            **existing,
            "code": m.get("code", existing.get("code", "")),
            "name": m.get("name", existing.get("name", "")),
            "length": m.get("length", existing.get("length")),
            "similarity": m.get("similarity", existing.get("similarity")),
            "date_range": m.get("date_range", existing.get("date_range", "")),
            "start_date": m.get("start_date", existing.get("start_date", "")),
            "highlight_start": m.get("highlight_start", existing.get("highlight_start", "")),
            "highlight_end": m.get("highlight_end", existing.get("highlight_end", "")),
            "original_rank": existing.get("original_rank") or (idx + 1),
            "status": status,
            "delete_reason": del_reason,
            "deleted_at": del_at,
            "rating": rating,
            "rated_at": rated_at,
            "note": note or "",
            "noted_at": noted_at,
            "expectation": expectation,
        }

    meta = {**(data.get("meta") or {}), **(fb.get("meta") or {})}
    eff_date = report_date or meta.get("generated_at") or ""

    candidates = []
    for key, rec in items.items():
        entry = {"key": key, **rec}
        hint = _timing_hint(eff_date, entry.get("deleted_at"), entry.get("delete_reason"))
        if hint:
            entry["timing_hint"] = hint
        if with_ohlcv:
            entry["ohlcv"] = ohlcv_by_key.get(key)
        candidates.append(entry)
    candidates.sort(key=lambda x: (x.get("original_rank") or 999, -(x.get("similarity") or 0)))

    target = data.get("target") or {}
    target_out = {
        "code": target.get("code") or meta.get("target_code", ""),
        "length": target.get("length"),
        "date_range": target.get("date_range", ""),
        "highlight_start": target.get("highlight_start", ""),
        "highlight_end": target.get("highlight_end", ""),
    }
    if with_ohlcv:
        target_out["ohlcv"] = _slice_ohlcv(
            target.get("ohlcv"), target.get("highlight_start", ""), target.get("highlight_end", "")
        )

    kept_cnt = sum(1 for c in candidates if c.get("status") == "kept")
    not_sim_cnt = sum(
        1 for c in candidates if c.get("status") == "deleted" and c.get("delete_reason") != "collapsed"
    )
    collapsed_cnt = sum(
        1 for c in candidates if c.get("status") == "deleted" and c.get("delete_reason") == "collapsed"
    )
    rated_cnt = sum(1 for c in candidates if c.get("rating"))

    return {
        "report_filename": filename,
        "report_date": eff_date,
        "meta": meta,
        "blind_mode_used": bool(edits.get("blindModeUsed") or fb.get("blind_mode_used")),
        "summary": {
            "total": len(candidates),
            "kept": kept_cnt,
            "deleted_not_similar": not_sim_cnt,
            "deleted_collapsed": collapsed_cnt,
            "rated": rated_cnt,
        },
        "target": target_out,
        "candidates": candidates,
    }


def load_feedback_from_path(
    input_path: Path,
    *,
    date_filter: str | None = None,
    only_with_feedback: bool = False,
    with_ohlcv: bool = False,
) -> list[dict]:
    records: list[dict] = []
    if input_path.is_file() and input_path.suffix.lower() == ".rpkg":
        with zipfile.ZipFile(input_path, "r") as zf:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            names = set(zf.namelist())
            for r in manifest.get("reports", []):
                dt = str(r.get("date") or "")
                fn = str(r.get("filename") or "")
                if date_filter and date_filter not in dt and date_filter.replace("-", "") not in fn:
                    continue
                hpath = f"reports/{r.get('id')}.html"
                if hpath not in names:
                    continue
                data = extract_data_from_html(zf.read(hpath).decode("utf-8", errors="ignore"))
                if not data or data.get("report_type") == "mark_annotate":
                    continue
                rec = extract_report_record(
                    data,
                    filename=fn,
                    report_date=dt,
                    edits=r.get("edits") or {},
                    with_ohlcv=with_ohlcv,
                )
                if only_with_feedback and not (
                    rec["summary"]["deleted_not_similar"]
                    or rec["summary"]["deleted_collapsed"]
                    or rec["summary"]["rated"]
                ):
                    continue
                records.append(rec)
    elif input_path.is_file():
        data = extract_data_from_html(input_path.read_text(encoding="utf-8", errors="ignore"))
        if data and data.get("report_type") != "mark_annotate":
            rec = extract_report_record(data, filename=input_path.name, with_ohlcv=with_ohlcv)
            records.append(rec)
    elif input_path.is_dir():
        for html_file in sorted(input_path.rglob("*.html")):
            if date_filter and date_filter.replace("-", "") not in html_file.name:
                continue
            data = extract_data_from_html(html_file.read_text(encoding="utf-8", errors="ignore"))
            if not data or data.get("report_type") == "mark_annotate":
                continue
            rec = extract_report_record(data, filename=html_file.name, with_ohlcv=with_ohlcv)
            if only_with_feedback and not (
                rec["summary"]["deleted_not_similar"]
                or rec["summary"]["deleted_collapsed"]
                or rec["summary"]["rated"]
            ):
                continue
            records.append(rec)
    else:
        raise FileNotFoundError(f"输入路径不存在：{input_path}")
    return records


def main() -> int:
    parser = argparse.ArgumentParser(description="导出形态匹配删留与打标反馈为干净 JSON")
    parser.add_argument("--input", required=True, help="HTML 文件、报告目录或 Sonetto .rpkg 包")
    parser.add_argument("--out", required=True, help="输出 JSON 文件路径")
    parser.add_argument("--date", default=None, help="仅筛选包含该日期的报告（如 2026-12-18）")
    parser.add_argument("--only-with-feedback", action="store_true", help="仅导出有删除或打标记录的报告")
    parser.add_argument("--with-ohlcv", action="store_true", help="附带目标与候选的精简 OHLCV+MA 数值")
    args = parser.parse_args()

    records = load_feedback_from_path(
        Path(args.input),
        date_filter=args.date,
        only_with_feedback=args.only_with_feedback,
        with_ohlcv=args.with_ohlcv,
    )
    payload = {
        "schema_version": 1,
        "exported_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "source": str(args.input),
        "report_count": len(records),
        "reports": records,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已导出 {len(records)} 份报告反馈 -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

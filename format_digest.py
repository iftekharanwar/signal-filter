#!/usr/bin/env python3
"""Format scored JSONL digest into Telegram MarkdownV2 output.

Groups items by AGE (not score) and dedups against sent history.
"""
import argparse
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parent
DIGEST_DIR = ROOT / "digest"
SENT_PATH = ROOT / "sent.json"
ISSUE_COUNTER_PATH = ROOT / "issue_counter.txt"

MDV2_SPECIALS = r"_*[]()~`>#+-=|{}.!"
_ESCAPE_RE = re.compile("([" + re.escape(MDV2_SPECIALS) + "])")

EMPTY_SENTINEL = "_No new signal since last issue\\._"


def esc(text: str) -> str:
    """Escape Telegram MarkdownV2 special characters."""
    if text is None:
        return ""
    return _ESCAPE_RE.sub(r"\\\1", str(text))


def parse_published(raw) -> date | None:
    """Parse a 'published' field value into a date, or None."""
    if not raw:
        return None
    try:
        s = str(raw).replace("Z", "+00:00")
        return datetime.fromisoformat(s).date()
    except Exception:
        return None


def format_item(item: dict) -> str:
    """Render a single item block in MarkdownV2."""
    title = esc(item.get("title", "").strip())
    source = esc(item.get("source", "").strip())
    url = item.get("url", "").strip()
    summary = esc(item.get("summary", "").strip())
    # URL inside () must escape ) and \
    safe_url = url.replace("\\", "\\\\").replace(")", "\\)")

    pub_date = parse_published(item.get("published"))
    if pub_date:
        date_str = esc(pub_date.strftime("%b %-d"))
        source_line = f"_{source} \u00b7 {date_str}_ \u00b7 [link]({safe_url})"
    else:
        source_line = f"_{source}_ \u00b7 [link]({safe_url})"

    lines = [
        f"*{title}*",
        source_line,
        summary,
    ]
    also = [a for a in item.get("also_covered_by", []) if a]
    if also:
        joined = ", ".join(esc(a) for a in also)
        lines.append(f"Also: {joined}")
    return "\n".join(lines)


def age_bucket(pub_date: date | None, today: date) -> str:
    """Return 'week' (<=7d), 'month' (8-30d), or 'older' (>30d or no date)."""
    if pub_date is None:
        return "older"
    age = (today - pub_date).days
    if age <= 7:
        return "week"
    if age <= 30:
        return "month"
    return "older"


def load_items(path: Path) -> list:
    if not path.exists():
        return []
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return items


def load_sent() -> dict:
    if not SENT_PATH.exists():
        return {}
    try:
        data = json.loads(SENT_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def read_issue_counter() -> int:
    if not ISSUE_COUNTER_PATH.exists():
        ISSUE_COUNTER_PATH.write_text("0\n", encoding="utf-8")
        return 0
    try:
        return int(ISSUE_COUNTER_PATH.read_text(encoding="utf-8").strip() or "0")
    except Exception:
        return 0


def write_issue_counter(n: int) -> None:
    ISSUE_COUNTER_PATH.write_text(f"{n}\n", encoding="utf-8")


def build_digest(items: list, d: date, issue_no: int) -> tuple[str, dict]:
    """Return (markdown, stats dict) for the given items. Items must already be dedup'd."""
    buckets = {"week": [], "month": [], "older": []}
    for it in items:
        b = age_bucket(parse_published(it.get("published")), d)
        buckets[b].append(it)

    for k in buckets:
        buckets[k].sort(key=lambda x: float(x.get("score", 0)), reverse=True)

    # Per-age-bucket caps (loose — rules+LLM already filtered to 116 good items).
    buckets["week"] = buckets["week"][:20]
    buckets["month"] = buckets["month"][:15]
    buckets["older"] = buckets["older"][:10]

    stats = {k: len(v) for k, v in buckets.items()}
    total = sum(stats.values())

    date_str = esc(d.strftime("%b %-d"))
    header = [
        f"\U0001F9ED AI Signal \u2014 Issue \\#{issue_no}",
        f"Sent {date_str} \u00b7 covering recent activity",
        "\u2014\u2014\u2014",
        "",
    ]

    if total == 0:
        return "\n".join(header) + EMPTY_SENTINEL + "\n", stats

    sections = [
        ("week", "\U0001F525 THIS WEEK"),
        ("month", "\U0001F4CC STILL WORTH READING"),
        ("older", "\u23F1 DEEPER CUTS"),
    ]
    out = list(header)
    for key, section_header in sections:
        if not buckets[key]:
            continue
        out.append(section_header)
        out.append("")
        for it in buckets[key]:
            out.append(format_item(it))
            out.append("")
    return "\n".join(out).rstrip() + "\n", stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--stdout", action="store_true", help="Print instead of writing file")
    args = ap.parse_args()

    d = datetime.strptime(args.date, "%Y-%m-%d").date() if args.date else date.today()
    ds = d.strftime("%Y-%m-%d")
    src = DIGEST_DIR / f"{ds}.jsonl"
    items = load_items(src)

    # Dedup against sent history.
    sent = load_sent()
    pre_count = len(items)
    items = [it for it in items if it.get("url", "").strip() not in sent]
    dropped = pre_count - len(items)

    # Determine issue number. We increment BEFORE building so the number
    # lands in the markdown; bump the counter file only after writing.
    prev_issue = read_issue_counter()
    issue_no = prev_issue + 1

    output, stats = build_digest(items, d, issue_no)

    if args.stdout:
        sys.stdout.write(output)
        return

    DIGEST_DIR.mkdir(parents=True, exist_ok=True)
    dst = DIGEST_DIR / f"{ds}.md"
    dst.write_text(output, encoding="utf-8")
    # Persist the incremented counter now that the md is on disk.
    write_issue_counter(issue_no)

    print(
        f"Wrote {dst} ({len(output.splitlines())} lines) "
        f"issue=#{issue_no} dedup_dropped={dropped} "
        f"week={stats['week']} month={stats['month']} older={stats['older']}\n"
    )
    preview = output.splitlines()[:40]
    print("\n".join(preview))


if __name__ == "__main__":
    main()

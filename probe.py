#!/usr/bin/env python3
"""signal-filter probe: ingest every working RSS feed from sources.yaml → raw/YYYY-MM-DD.jsonl."""
import json, sys, pathlib, datetime as dt
from email.utils import parsedate_to_datetime
import yaml, requests, feedparser

ROOT = pathlib.Path(__file__).parent
UA = "Mozilla/5.0 SignalFilter/0.1"
TIMEOUT = 15
SECTIONS = ["newsletters", "lab_blogs", "chinese_labs", "academic_labs",
            "subreddits", "hackernews", "arxiv", "github_trending"]


def load_yaml(path):
    return yaml.safe_load(open(path))


def collect_feeds(cfg):
    """Walk sources.yaml and yield (name, category, tier, weight, rss_url)."""
    for section in SECTIONS:
        data = cfg.get(section)
        if data is None:
            continue
        # arxiv.raw_feeds is a list of single-key dicts like {"cs.CL": url}
        if section == "arxiv":
            for entry in (data.get("raw_feeds") or []):
                for k, v in entry.items():
                    if v:
                        yield (f"arXiv {k}", "arxiv", None, None, v)
            continue
        items = data if isinstance(data, list) else []
        for it in items:
            if not isinstance(it, dict):
                continue
            rss = it.get("rss")
            if not rss:
                continue
            yield (it.get("name", "?"), section, it.get("tier"), it.get("weight"), rss)


def iso(val):
    """Normalize published/updated to ISO string, or None."""
    if not val:
        return None
    try:
        return parsedate_to_datetime(val).isoformat()
    except Exception:
        try:
            return dt.datetime.fromisoformat(val.replace("Z", "+00:00")).isoformat()
        except Exception:
            return val  # keep raw string rather than drop


def fetch(url):
    r = requests.get(url, headers={"User-Agent": UA}, timeout=TIMEOUT)
    return r.status_code, r.content


def main():
    cfg = load_yaml(ROOT / "sources.yaml")
    today = dt.date.today().isoformat()
    fetched_at = dt.datetime.now(dt.timezone.utc).isoformat()
    raw_dir = ROOT / "raw"
    raw_dir.mkdir(exist_ok=True)
    out_path = raw_dir / f"{today}.jsonl"

    rows, total, ok, failed = [], 0, 0, 0
    with out_path.open("w") as out:
        for name, category, tier, weight, url in collect_feeds(cfg):
            try:
                status, body = fetch(url)
                if status != 200:
                    raise RuntimeError(f"HTTP {status}")
                parsed = feedparser.parse(body)
                if parsed.bozo and not parsed.entries:
                    raise RuntimeError(f"parse error: {parsed.bozo_exception}")
                entries = parsed.entries
                ok += 1
            except Exception as e:
                print(f"[FAIL] {name}: {e}", file=sys.stderr)
                rows.append((name, category, "ERR", 0, None, str(e)[:60]))
                failed += 1
                continue

            freshest_age = None
            sample = entries[0].get("title", "") if entries else ""
            for e in entries:
                pub = iso(e.get("published") or e.get("updated"))
                if pub:
                    try:
                        age = (dt.datetime.now(dt.timezone.utc)
                               - dt.datetime.fromisoformat(pub).astimezone(dt.timezone.utc)).days
                        if freshest_age is None or age < freshest_age:
                            freshest_age = age
                    except Exception:
                        pass
                out.write(json.dumps({
                    "source": name, "source_category": category,
                    "tier": tier, "weight": weight,
                    "title": e.get("title"), "url": e.get("link"),
                    "published": pub,
                    "summary": (e.get("summary") or "")[:500],
                    "author": e.get("author"),
                    "id": e.get("id") or e.get("link"),
                    "fetched_at": fetched_at, "http_status": status,
                }) + "\n")
                total += 1
            rows.append((name, category, str(status), len(entries), freshest_age, sample[:60]))

    print(f"\nWrote {total} items to {out_path}")
    print(f"Sources: {ok} ok, {failed} failed\n")
    header = ("source", "category", "status", "items", "age_d", "sample")
    print("\t".join(header))
    print("\t".join(["-" * len(h) for h in header]))
    for r in rows:
        print("\t".join(str(x) if x is not None else "-" for x in r))


if __name__ == "__main__":
    main()

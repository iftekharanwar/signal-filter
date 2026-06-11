#!/usr/bin/env python3
"""signal-filter scraper probe: non-RSS ingesters → appends to raw/YYYY-MM-DD.jsonl."""
import json, sys, re, pathlib, datetime as dt
import requests
from bs4 import BeautifulSoup

ROOT = pathlib.Path(__file__).parent
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 SignalFilter/0.1"
TIMEOUT = 20
HDRS = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8"}
FETCHED_AT = dt.datetime.now(dt.timezone.utc).isoformat()
COUNTS = {}


def emit(out, name, category, tier, weight, title, url, published, summary, author, _id,
         status, method, **extra):
    rec = {"source": name, "source_category": category, "tier": tier, "weight": weight,
           "title": title, "url": url, "published": published,
           "summary": (summary or "")[:500] if summary else None,
           "author": author, "id": _id or url,
           "fetched_at": FETCHED_AT, "http_status": status, "scrape_method": method}
    rec.update(extra)
    out.write(json.dumps(rec) + "\n")
    COUNTS[name] = COUNTS.get(name, 0) + 1


def get(url, headers=None):
    h = dict(HDRS)
    if headers:
        h.update(headers)
    r = requests.get(url, headers=h, timeout=TIMEOUT)
    return r.status_code, r.text, r.content


def scrape_anthropic(out, name, url, tier, weight):
    """Anthropic news & research — SPA, posts in <a href='/news/...'> or '/research/...'."""
    try:
        status, text, _ = get(url)
        if status != 200:
            raise RuntimeError(f"HTTP {status}")
        soup = BeautifulSoup(text, "lxml")
        prefix = "/news/" if "news" in url else "/research/"
        seen = set()
        n = 0
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if not href.startswith(prefix) or href == prefix or href in seen:
                continue
            seen.add(href)
            full = "https://www.anthropic.com" + href
            title = " ".join(a.get_text(" ", strip=True).split())
            if not title or len(title) < 5:
                continue
            # Try to pull a date sibling
            date = None
            parent = a.find_parent()
            if parent:
                m = re.search(r"(\w{3,9}\s+\d{1,2},\s*20\d{2})", parent.get_text(" "))
                if m:
                    try:
                        date = dt.datetime.strptime(m.group(1), "%b %d, %Y").isoformat()
                    except Exception:
                        try:
                            date = dt.datetime.strptime(m.group(1), "%B %d, %Y").isoformat()
                        except Exception:
                            pass
            emit(out, name, "lab_blogs", tier, weight, title[:200], full, date, None, None,
                 full, status, "scrape")
            n += 1
        if n == 0:
            print(f"[WARN] {name}: found 0 items — HTML structure may have changed", file=sys.stderr)
    except Exception as e:
        print(f"[FAIL] {name}: {e}", file=sys.stderr)


def scrape_meta_ai(out):
    """Meta AI blog — SPA, absolute hrefs."""
    name, url = "Meta AI / FAIR", "https://ai.meta.com/blog/"
    try:
        status, text, _ = get(url)
        if status != 200:
            raise RuntimeError(f"HTTP {status}")
        # The HTML uses full absolute URLs; parse via regex to avoid SPA noise
        hrefs = set(re.findall(r'"(https://ai\.meta\.com/blog/[a-z0-9\-]+/?)"', text))
        if not hrefs:
            print(f"[WARN] {name}: 0 items — HTML structure may have changed", file=sys.stderr)
            return
        soup = BeautifulSoup(text, "lxml")
        link_to_title = {}
        for a in soup.find_all("a", href=True):
            h = a["href"]
            if h in hrefs:
                title = " ".join(a.get_text(" ", strip=True).split())
                if title and len(title) >= 5 and h not in link_to_title:
                    link_to_title[h] = title
        for h in hrefs:
            title = link_to_title.get(h) or h.rstrip("/").rsplit("/", 1)[-1].replace("-", " ").title()
            emit(out, name, "lab_blogs", None, 0.9, title[:200], h, None, None, None,
                 h, status, "scrape")
    except Exception as e:
        print(f"[FAIL] {name}: {e}", file=sys.stderr)


def scrape_transformer_circuits(out):
    name, url = "Transformer Circuits", "https://transformer-circuits.pub/"
    try:
        status, text, _ = get(url)
        if status != 200:
            raise RuntimeError(f"HTTP {status}")
        soup = BeautifulSoup(text, "lxml")
        seen, n = set(), 0
        # Each post is typically an <a href="YYYY/slug/index.html"> with title text
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if not re.match(r"^\d{4}/", href) or href in seen:
                continue
            seen.add(href)
            full = url + href if not href.startswith("http") else href
            title = " ".join(a.get_text(" ", strip=True).split())
            if not title or len(title) < 5:
                continue
            # Year from href
            ym = re.match(r"^(\d{4})/", href)
            pub = f"{ym.group(1)}-01-01T00:00:00" if ym else None
            emit(out, name, "newsletters", "A", 0.95, title[:200], full, pub, None, None,
                 full, status, "scrape")
            n += 1
        if n == 0:
            print(f"[WARN] {name}: found 0 items — HTML structure may have changed", file=sys.stderr)
    except Exception as e:
        print(f"[FAIL] {name}: {e}", file=sys.stderr)


def scrape_the_batch(out):
    name, url = "The Batch", "https://www.deeplearning.ai/the-batch/"
    try:
        status, text, _ = get(url)
        if status != 200:
            raise RuntimeError(f"HTTP {status}")
        soup = BeautifulSoup(text, "lxml")
        seen, n = set(), 0
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if "/the-batch/" not in href or "/tag/" in href or "/page/" in href:
                continue
            if href.rstrip("/").endswith("/the-batch") or href in seen:
                continue
            seen.add(href)
            full = href if href.startswith("http") else "https://www.deeplearning.ai" + href
            title = " ".join(a.get_text(" ", strip=True).split())
            if not title:
                # Fall back to URL slug
                slug = full.rstrip("/").rsplit("/", 1)[-1]
                title = slug.replace("-", " ").title()
            if len(title) < 4:
                continue
            emit(out, name, "newsletters", "B", 0.75, title[:200], full, None, None, None,
                 full, status, "scrape")
            n += 1
        if n == 0:
            print(f"[WARN] {name}: found 0 items — HTML structure may have changed", file=sys.stderr)
    except Exception as e:
        print(f"[FAIL] {name}: {e}", file=sys.stderr)


def fetch_hf_daily_papers(out):
    name, url = "HuggingFace Daily Papers", "https://huggingface.co/api/daily_papers"
    try:
        status, _, body = get(url, headers={"Accept": "application/json"})
        if status != 200:
            raise RuntimeError(f"HTTP {status}")
        data = json.loads(body)
        if not isinstance(data, list):
            raise RuntimeError("unexpected JSON shape")
        for p in data:
            paper = p.get("paper") or {}
            pid = paper.get("id") or p.get("id")
            title = paper.get("title") or p.get("title")
            summary = paper.get("summary") or p.get("summary")
            pub = p.get("publishedAt") or paper.get("publishedAt")
            authors = paper.get("authors") or []
            author = ", ".join([a.get("name", "") for a in authors[:3]]) if authors else None
            url_ = f"https://arxiv.org/abs/{pid}" if pid else None
            emit(out, name, "evaluations", None, 0.85, title, url_, pub, summary, author,
                 pid, status, "api", upvotes=p.get("numUpvotes"))
    except Exception as e:
        print(f"[FAIL] {name}: {e}", file=sys.stderr)


def scrape_deepseek(out):
    name = "DeepSeek"
    # api-docs 404 per validation; try homepage + HF profile
    for url, category in [("https://www.deepseek.com/", "chinese_labs"),
                          ("https://huggingface.co/deepseek-ai", "chinese_labs")]:
        try:
            status, text, _ = get(url)
            if status != 200:
                raise RuntimeError(f"HTTP {status}")
            soup = BeautifulSoup(text, "lxml")
            n = 0
            if "huggingface" in url:
                # HF profile: model cards as <a href="/deepseek-ai/..."> with model names
                seen = set()
                for a in soup.find_all("a", href=True):
                    href = a["href"]
                    if not href.startswith("/deepseek-ai/") or href == "/deepseek-ai/":
                        continue
                    if href in seen:
                        continue
                    seen.add(href)
                    title = " ".join(a.get_text(" ", strip=True).split())
                    if not title or len(title) < 3:
                        continue
                    full = "https://huggingface.co" + href
                    emit(out, name + " (HF)", category, None, 1.0, title[:200], full,
                         None, None, None, full, status, "scrape")
                    n += 1
            else:
                # Homepage: pull out news-ish links & titles
                for a in soup.find_all("a", href=True):
                    href = a["href"]
                    title = " ".join(a.get_text(" ", strip=True).split())
                    if not title or len(title) < 10:
                        continue
                    if "news" not in href.lower() and "blog" not in href.lower() and "release" not in href.lower():
                        continue
                    full = href if href.startswith("http") else "https://www.deepseek.com" + href
                    emit(out, name, category, None, 1.0, title[:200], full,
                         None, None, None, full, status, "scrape")
                    n += 1
            if n == 0:
                print(f"[WARN] {name} ({url}): 0 items", file=sys.stderr)
        except Exception as e:
            print(f"[FAIL] {name} ({url}): {e}", file=sys.stderr)


def fetch_reddit(out):
    subs = [
        ("r/LocalLLaMA", "LocalLLaMA", "S", 1.0),
        ("r/MachineLearning", "MachineLearning", "S", 1.0),
        ("r/StableDiffusion", "StableDiffusion", "A", 0.7),
        ("r/AI_Agents", "AI_Agents", "A", 0.7),
    ]
    for name, sub, tier, weight in subs:
        try:
            url = f"https://www.reddit.com/r/{sub}/top.json?t=day&limit=50"
            status, _, body = get(url, headers={"User-Agent": UA, "Accept": "application/json"})
            if status != 200:
                raise RuntimeError(f"HTTP {status}")
            data = json.loads(body)
            for child in data.get("data", {}).get("children", []):
                p = child.get("data", {})
                pub = None
                if p.get("created_utc"):
                    pub = dt.datetime.fromtimestamp(p["created_utc"], tz=dt.timezone.utc).isoformat()
                emit(out, name, "subreddits", tier, weight,
                     p.get("title"), "https://www.reddit.com" + (p.get("permalink") or ""),
                     pub, (p.get("selftext") or "")[:500], p.get("author"),
                     p.get("name"), status, "api",
                     upvotes=p.get("ups"), flair=p.get("link_flair_text"),
                     num_comments=p.get("num_comments"),
                     external_url=p.get("url"))
        except Exception as e:
            print(f"[FAIL] {name}: {e}", file=sys.stderr)


def fetch_hn_comments(out, today_path):
    """For HN items with >200 points today, pull top comments via Algolia."""
    name = "HN comments (Algolia)"
    ids = []
    try:
        with open(today_path) as f:
            for line in f:
                d = json.loads(line)
                if d.get("source_category") != "hackernews":
                    continue
                summ = d.get("summary") or ""
                m_pts = re.search(r"Points:\s*(\d+)", summ)
                m_id = re.search(r"item\?id=(\d+)", (d.get("id") or "") + " " + summ)
                if m_pts and m_id and int(m_pts.group(1)) > 200:
                    ids.append(m_id.group(1))
    except Exception as e:
        print(f"[FAIL] {name}: read today file: {e}", file=sys.stderr)
        return
    seen = set()
    for hid in ids:
        if hid in seen:
            continue
        seen.add(hid)
        try:
            status, _, body = get(f"https://hn.algolia.com/api/v1/items/{hid}",
                                  headers={"Accept": "application/json"})
            if status != 200:
                continue
            data = json.loads(body)
            # Flatten children, take top 10 by points
            comments = [c for c in (data.get("children") or []) if c.get("text")]
            comments.sort(key=lambda c: (c.get("points") or 0), reverse=True)
            for c in comments[:10]:
                # Algolia often returns null points for comments; keep top-10 regardless
                cid = c.get("id")
                emit(out, name, "hackernews", None, 0.9,
                     f"Comment on HN#{hid}", f"https://news.ycombinator.com/item?id={cid}",
                     c.get("created_at"),
                     BeautifulSoup(c.get("text") or "", "lxml").get_text(" ", strip=True),
                     c.get("author"), str(cid), status, "api",
                     upvotes=c.get("points"), parent_id=hid)
        except Exception as e:
            print(f"[FAIL] {name} item {hid}: {e}", file=sys.stderr)


def main():
    today = dt.date.today().isoformat()
    out_path = ROOT / "raw" / f"{today}.jsonl"
    out_path.parent.mkdir(exist_ok=True)
    with out_path.open("a") as out:
        scrape_anthropic(out, "Anthropic News", "https://www.anthropic.com/news", None, 1.0)
        scrape_anthropic(out, "Anthropic Research", "https://www.anthropic.com/research", None, 1.0)
        scrape_meta_ai(out)
        scrape_transformer_circuits(out)
        scrape_the_batch(out)
        fetch_hf_daily_papers(out)
        scrape_deepseek(out)
        fetch_reddit(out)
    # HN comments: needs to read the file we just wrote to (plus probe.py's prior content)
    with out_path.open("a") as out:
        fetch_hn_comments(out, out_path)
    print(f"\nAppended to {out_path}")
    print("\nPer-source counts:")
    for k, v in sorted(COUNTS.items(), key=lambda x: -x[1]):
        print(f"  {v:>5}  {k}")


if __name__ == "__main__":
    main()

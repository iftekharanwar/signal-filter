#!/usr/bin/env python3
"""signal-filter pipeline: raw/YYYY-MM-DD.jsonl -> digest/YYYY-MM-DD.jsonl.

Stage 1: deterministic rules (age, title sanity, dedup, per-source caps).
Stage 2: LLM scoring with Gemini 2.5 Flash (editorial policy as system prompt).
Stage 3: semantic-ish clustering via Jaccard on title tokens.
Stage 4: sort + write digest jsonl + print human-readable top 20.
"""
import argparse, datetime as dt, hashlib, json, os, pathlib, re, sys, time
from collections import defaultdict
from urllib.parse import urlparse

ROOT = pathlib.Path(__file__).parent
MAX_AGE_DAYS = 7
MIN_TITLE_LEN = 20
MAX_EMOJIS = 5
SCORE_THRESHOLD = 7.0
BATCH_SIZE = 20
JACCARD_THRESHOLD = 0.8

# emoji range is coarse but catches the usual suspects in RSS titles
EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF]"
)

BAD_PHRASES = [
    r"\bi'?m excited to announce\b",
    r"\bchanged my life\b",
    r"\bbeats? (gpt|claude|gemini)\b",
    r"\bagi is here\b",
    r"\bnobody is talking about\b",
    r"\b10\+? ai tools\b",
    r"\bai tools you need\b",
    r"\bmind[- ]?blowing\b",
    r"\bgame[- ]?changer\b",
    r"\bthis will change everything\b",
    r"\bai girlfriend\b",
    r"\bwaifu\b",
    r"\bnsfw\b",
]
BAD_RE = re.compile("|".join(BAD_PHRASES), re.IGNORECASE)

# per-source caps (source name -> max items kept after sort-by-newest)
SOURCE_CAPS = {
    "OpenAI Blog": 5,
    "Hugging Face Blog": 5,
    "HN comments (Algolia)": 20,
    "arXiv cs.LG": 10,
}

EDITORIAL_POLICY = """\
You are the editor of "The AI signal filter — what smart people are actually
paying attention to today, explained so you get it in 5 minutes."

AUDIENCE: Curious professionals and students who want to stay current on AI
but are drowning in hype. Technically literate but not researchers.

SURFACE (score 7-10):
- Frontier lab releases (OpenAI, Anthropic, Google DeepMind, Meta, xAI,
  Mistral, DeepSeek, Qwen) with substance: new models, capabilities, papers.
- Credible AI thinkers explaining why something matters.
- Papers introducing genuinely new ideas (not incremental benchmarks).
- Real product launches that change how people work.
- Contrarian evidence: things that DIDN'T work, reproduction failures.
- "Why this matters" analysis.

KILL (score 0-3):
- "AI X beats AI Y" hype without methodology.
- "This is the future" / "Nobody is talking about X" posts.
- Funding/personnel posts without product substance.
- "10 AI tools you need" listicles.
- Hustle content, founder inspiration.
- Drama: Musk/Altman feuds, Twitter fights.
- AI girlfriends, waifu, NSFW.
- Crypto x AI.
- Recycled news (>48h old unless new angle).

TONE OF SUMMARIES:
Calm, factual, respectful. 2 sentences max per item.
First: what happened. Second: why it matters.
No hype words. No emojis. No clickbait.
"""


# ---------- helpers ----------

def parse_iso(s):
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(
            dt.timezone.utc
        )
    except Exception:
        return None


def stable_id(item):
    return item.get("id") or item.get("url") or hashlib.md5(
        (item.get("title") or "").encode()
    ).hexdigest()


def tokens(title):
    return set(re.findall(r"[a-z0-9]{3,}", (title or "").lower()))


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def domain(url):
    try:
        return urlparse(url).netloc.lower().lstrip("www.")
    except Exception:
        return ""


# ---------- Stage 1: rules ----------

def stage_rules(items, now):
    """Apply deterministic filters and per-source caps. Returns kept list + stats."""
    stats = defaultdict(int)
    kept = []
    seen_urls = set()

    for it in items:
        stats["in"] += 1
        title = (it.get("title") or "").strip()

        if len(title) < MIN_TITLE_LEN:
            stats["drop_short_title"] += 1
            continue
        if len(EMOJI_RE.findall(title)) > MAX_EMOJIS:
            stats["drop_emojis"] += 1
            continue
        if BAD_RE.search(title):
            stats["drop_bad_phrase"] += 1
            continue

        pub = parse_iso(it.get("published"))
        # keep null-published items (policy says "if null, keep")
        if pub is not None and (now - pub).days > MAX_AGE_DAYS:
            stats["drop_old"] += 1
            continue

        url = (it.get("url") or "").strip()
        if url and url in seen_urls:
            stats["drop_dup_url"] += 1
            continue
        if url:
            seen_urls.add(url)

        it["_id"] = stable_id(it)
        it["_pub"] = pub
        it["_title_toks"] = tokens(title)
        kept.append(it)

    # per-source caps: sort newest first, trim
    by_source = defaultdict(list)
    for it in kept:
        by_source[it.get("source")].append(it)
    capped = []
    for src, arr in by_source.items():
        cap = SOURCE_CAPS.get(src)
        if cap is not None and len(arr) > cap:
            arr.sort(key=lambda x: x["_pub"] or dt.datetime.min.replace(
                tzinfo=dt.timezone.utc
            ), reverse=True)
            stats["drop_source_cap"] += len(arr) - cap
            arr = arr[:cap]
        capped.extend(arr)

    return capped, stats


# ---------- Stage 2: LLM scoring ----------

def score_batch_dryrun(batch):
    """Heuristic fallback when GOOGLE_API_KEY is missing.

    We give tier-S/A items a decent score so the pipeline has output to show.
    """
    results = []
    for it in batch:
        tier = it.get("tier")
        base = {"S": 8.0, "A": 7.5, "B": 6.0}.get(tier, 5.5)
        results.append({
            "id": it["_id"],
            "score": base,
            "reason": f"[DRY-RUN] tier={tier} — no LLM scoring applied",
            "summary": (it.get("title") or "")[:240],
        })
    return results


def score_batch_llm(batch, model):
    """Ask Gemini to score + summarize a batch. Returns list of dicts."""
    payload = [{
        "id": it["_id"],
        "title": it.get("title") or "",
        "source": it.get("source") or "",
        "summary": (it.get("summary") or "")[:400],
    } for it in batch]

    prompt = (
        EDITORIAL_POLICY
        + "\n\nFor EACH item below, return a JSON object with keys: "
        "id, score (number 0-10), reason (one short sentence), "
        "summary (2 sentences max, factual tone per policy).\n"
        "Return ONLY a JSON array, no prose, no code fences.\n\n"
        "ITEMS:\n" + json.dumps(payload, ensure_ascii=False)
    )

    resp = model.generate_content(
        prompt,
        generation_config={"response_mime_type": "application/json",
                           "temperature": 0.2},
    )
    text = resp.text.strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # strip any stray code fence
        text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
        data = json.loads(text)
    return data if isinstance(data, list) else []


def stage_llm(items, api_key):
    stats = {"scored": 0, "survived": 0, "dry_run": api_key is None}
    if not items:
        return [], stats

    model = None
    if api_key:
        import google.generativeai as genai
        genai.configure(api_key=api_key)
        model = genai.GenerativeModel("gemini-2.5-flash")

    id_to_item = {it["_id"]: it for it in items}
    scored = []

    for i in range(0, len(items), BATCH_SIZE):
        batch = items[i:i + BATCH_SIZE]
        try:
            results = (score_batch_llm(batch, model) if model
                       else score_batch_dryrun(batch))
        except Exception as e:
            print(f"[WARN] batch {i // BATCH_SIZE} failed: {e}",
                  file=sys.stderr)
            results = score_batch_dryrun(batch)  # degrade gracefully
        stats["scored"] += len(results)

        for r in results:
            it = id_to_item.get(r.get("id"))
            if not it:
                continue
            raw = float(r.get("score") or 0)
            weight = it.get("weight") or 0.5
            # weight prior: multiplier in [0.5, 1.0]
            final = raw * (0.5 + 0.5 * weight)
            it["_score"] = round(final, 2)
            it["_raw_score"] = raw
            it["_reason"] = (r.get("reason") or "")[:200]
            it["_summary"] = (r.get("summary") or "").strip()
            if final >= SCORE_THRESHOLD:
                scored.append(it)
        if model:
            time.sleep(0.2)  # gentle on free-tier quotas

    stats["survived"] = len(scored)
    return scored, stats


# ---------- Stage 3: cluster dedup ----------

TIER_RANK = {"S": 3, "A": 2, "B": 1, "C": 0, None: 0}


def stage_cluster(items):
    """Merge near-duplicate titles. Keep highest-tier representative."""
    clusters = []  # list of [representative_item, [also_covered_by sources]]
    for it in sorted(items, key=lambda x: x.get("_score", 0), reverse=True):
        dom = domain(it.get("url") or "")
        toks = it["_title_toks"]
        merged = False
        for c in clusters:
            rep = c[0]
            if jaccard(toks, rep["_title_toks"]) >= JACCARD_THRESHOLD or (
                dom and dom == domain(rep.get("url") or "")
                and jaccard(toks, rep["_title_toks"]) >= 0.5
            ):
                # promote if this item is from a higher-tier source
                if TIER_RANK.get(it.get("tier")) > TIER_RANK.get(rep.get("tier")):
                    c[1].append(rep.get("source"))
                    c[0] = it
                else:
                    c[1].append(it.get("source"))
                merged = True
                break
        if not merged:
            clusters.append([it, []])

    out = []
    for rep, others in clusters:
        rep["_also_covered_by"] = sorted({s for s in others if s
                                          and s != rep.get("source")})
        out.append(rep)
    return out


# ---------- Stage 4: output ----------

def write_digest(items, out_path):
    out_path.parent.mkdir(exist_ok=True)
    with out_path.open("w") as f:
        for it in items:
            f.write(json.dumps({
                "id": it["_id"],
                "title": it.get("title"),
                "url": it.get("url"),
                "source": it.get("source"),
                "also_covered_by": it.get("_also_covered_by", []),
                "score": it.get("_score"),
                "summary": it.get("_summary") or "",
                "published": it.get("published"),
            }, ensure_ascii=False) + "\n")


def print_top(items, n=20):
    print("\n" + "=" * 70)
    print(f"  TOP {min(n, len(items))} — daily AI digest")
    print("=" * 70)
    for i, it in enumerate(items[:n], 1):
        also = it.get("_also_covered_by") or []
        extra = f" (+{len(also)} more)" if also else ""
        print(f"\n{i:2d}. [{it.get('_score')}] {it.get('title')}")
        print(f"    source: {it.get('source')}{extra}")
        if it.get("_summary"):
            print(f"    {it['_summary']}")


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=dt.date.today().isoformat())
    ap.add_argument("--raw-dir", default=str(ROOT / "raw"))
    ap.add_argument("--out-dir", default=str(ROOT / "digest"))
    args = ap.parse_args()

    raw_path = pathlib.Path(args.raw_dir) / f"{args.date}.jsonl"
    if not raw_path.exists():
        sys.exit(f"raw file not found: {raw_path}")

    items = [json.loads(l) for l in raw_path.open() if l.strip()]
    now = dt.datetime.now(dt.timezone.utc)
    print(f"Loaded {len(items)} items from {raw_path}")

    kept, s1 = stage_rules(items, now)
    print(f"\n[stage 1: rules] {s1['in']} -> {len(kept)}  "
          f"(short={s1['drop_short_title']} emojis={s1['drop_emojis']} "
          f"bad={s1['drop_bad_phrase']} old={s1['drop_old']} "
          f"dup={s1['drop_dup_url']} cap={s1['drop_source_cap']})")

    api_key = os.environ.get("GOOGLE_API_KEY")
    scored, s2 = stage_llm(kept, api_key)
    tag = "DRY-RUN" if s2["dry_run"] else "LLM"
    print(f"[stage 2: {tag}]  {len(kept)} -> {len(scored)} "
          f"(scored={s2['scored']}, threshold={SCORE_THRESHOLD})")

    if s2["dry_run"]:
        by_src = defaultdict(int)
        for it in kept:
            by_src[it.get("source")] += 1
        print("\n[dry-run] per-source breakdown after rules:")
        for src, n in sorted(by_src.items(), key=lambda x: -x[1])[:20]:
            print(f"  {n:4d}  {src}")
        print("\nSet GOOGLE_API_KEY to run LLM scoring.")

    clustered = stage_cluster(scored)
    print(f"[stage 3: cluster] {len(scored)} -> {len(clustered)}")

    clustered.sort(key=lambda x: x.get("_score", 0), reverse=True)

    out_path = pathlib.Path(args.out_dir) / f"{args.date}.jsonl"
    write_digest(clustered, out_path)
    print(f"[stage 4: wrote]   {len(clustered)} items -> {out_path}")

    print_top(clustered, 20)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Minimal Telegram bot for daily AI signal digest.

Usage:
  python bot.py --send                       send today's digest to subscribers
  python bot.py --send --date 2026-04-18     send a specific day
  python bot.py --send --dry-run             split and print to stdout, don't hit Telegram
  python bot.py --poll                       run /start /stop subscription loop
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
ENV_PATH = ROOT / ".env"
SUBS_PATH = ROOT / "subscribers.json"
SENT_PATH = ROOT / "sent.json"
DIGEST_DIR = ROOT / "digest"
TG_API = "https://api.telegram.org/bot{token}/{method}"
MAX_LEN = 4096
SECTION_MARKERS = ("🔥 THIS WEEK", "📌 STILL WORTH READING", "⏱ DEEPER CUTS")
EMPTY_SENTINEL = "No new signal since last issue"
# Match MarkdownV2 [link](URL) — URL ends at the first unescaped ')'.
_LINK_URL_RE = re.compile(r"\[link\]\(((?:\\.|[^)\\])+)\)")


def load_env():
    if not ENV_PATH.exists():
        return
    for line in ENV_PATH.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def need_token():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        print("ERROR: TELEGRAM_BOT_TOKEN not set.", file=sys.stderr)
        print("Create a bot via @BotFather on Telegram, then add", file=sys.stderr)
        print(f"  TELEGRAM_BOT_TOKEN=xxx", file=sys.stderr)
        print(f"to {ENV_PATH}", file=sys.stderr)
        sys.exit(1)
    return token


def load_subscribers():
    if SUBS_PATH.exists():
        try:
            return [str(c) for c in json.loads(SUBS_PATH.read_text())]
        except Exception as e:
            print(f"WARN: could not parse {SUBS_PATH}: {e}", file=sys.stderr)
    raw = os.environ.get("DIGEST_CHAT_ID", "").strip()
    return [c.strip() for c in raw.split(",") if c.strip()] if raw else []


def save_subscribers(subs):
    SUBS_PATH.write_text(json.dumps(sorted(set(subs)), indent=2))


def split_digest(md):
    """Split markdown into chunks <= MAX_LEN, preferring section, then item boundaries."""
    # Find section boundaries (each section starts at its marker)
    idxs = []
    for marker in SECTION_MARKERS:
        i = md.find(marker)
        if i != -1:
            idxs.append(i)
    idxs.sort()
    sections = []
    if not idxs or idxs[0] > 0:
        sections.append(md[: idxs[0]] if idxs else md)
    for j, start in enumerate(idxs):
        end = idxs[j + 1] if j + 1 < len(idxs) else len(md)
        sections.append(md[start:end])

    chunks = []
    buf = ""
    for sec in sections:
        if len(sec) <= MAX_LEN and len(buf) + len(sec) <= MAX_LEN:
            buf += sec
            continue
        if buf:
            chunks.append(buf.rstrip())
            buf = ""
        if len(sec) <= MAX_LEN:
            buf = sec
            continue
        # Section too big: split on blank lines (item boundaries)
        items = sec.split("\n\n")
        cur = ""
        for item in items:
            piece = item + "\n\n"
            if len(cur) + len(piece) > MAX_LEN:
                if cur:
                    chunks.append(cur.rstrip())
                cur = piece
            else:
                cur += piece
        if cur:
            buf = cur
    if buf:
        chunks.append(buf.rstrip())
    return [c for c in chunks if c.strip()]


def send_message(token, chat_id, text):
    url = TG_API.format(token=token, method="sendMessage")
    r = requests.post(url, json={
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "MarkdownV2",
        "disable_web_page_preview": True,
    }, timeout=30)
    if not r.ok:
        raise RuntimeError(f"{r.status_code} {r.text[:300]}")
    return r.json()


def extract_urls(md: str) -> list:
    """Pull URLs out of [link](URL) patterns in the MarkdownV2 digest."""
    urls = []
    seen = set()
    for m in _LINK_URL_RE.finditer(md):
        raw = m.group(1)
        # Un-escape the MarkdownV2 escaping we applied when writing the URL.
        url = raw.replace("\\)", ")").replace("\\\\", "\\")
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def load_sent() -> dict:
    if not SENT_PATH.exists():
        return {}
    try:
        data = json.loads(SENT_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as e:
        print(f"WARN: could not parse {SENT_PATH}: {e}", file=sys.stderr)
        return {}


def save_sent(sent: dict) -> None:
    SENT_PATH.write_text(json.dumps(sent, indent=2, sort_keys=True), encoding="utf-8")


def cmd_send(date_str, dry_run):
    path = DIGEST_DIR / f"{date_str}.md"
    if not path.exists():
        print(f"ERROR: digest not found: {path}", file=sys.stderr)
        sys.exit(1)
    md = path.read_text()

    # Empty-digest short-circuit: nothing new since last issue.
    if EMPTY_SENTINEL in md:
        print("Digest has no new items; skipping send.", file=sys.stderr)
        sys.exit(0)

    chunks = split_digest(md)
    print(f"Split {len(md)} chars into {len(chunks)} message(s).", file=sys.stderr)

    if dry_run:
        for i, c in enumerate(chunks, 1):
            print(f"\n===== MESSAGE {i}/{len(chunks)} ({len(c)} chars, {c.count(chr(10)) + 1} lines) =====")
            print(c)
        return

    token = need_token()
    subs = load_subscribers()
    if not subs:
        print("ERROR: no subscribers (subscribers.json missing and DIGEST_CHAT_ID empty).", file=sys.stderr)
        sys.exit(1)

    all_ok = True
    for chat_id in subs:
        print(f"-> sending to {chat_id}", file=sys.stderr)
        for i, c in enumerate(chunks, 1):
            try:
                send_message(token, chat_id, c)
            except Exception as e:
                print(f"   [err msg {i} to {chat_id}] {e}", file=sys.stderr)
                all_ok = False
                break
            time.sleep(1)

    if all_ok:
        urls = extract_urls(md)
        sent = load_sent()
        today = dt.date.today().isoformat()
        added = 0
        for u in urls:
            if u not in sent:
                sent[u] = today
                added += 1
        save_sent(sent)
        print(f"Recorded {added} new URL(s) in {SENT_PATH.name} (total: {len(sent)}).", file=sys.stderr)
    else:
        print("One or more sends failed; NOT updating sent.json.", file=sys.stderr)


def cmd_poll():
    token = need_token()
    offset = 0
    url = TG_API.format(token=token, method="getUpdates")
    print("Polling for /start and /stop (Ctrl-C to quit)...", file=sys.stderr)
    while True:
        try:
            r = requests.get(url, params={"offset": offset, "timeout": 30}, timeout=60)
            data = r.json()
            for upd in data.get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message") or {}
                text = (msg.get("text") or "").strip()
                chat_id = str((msg.get("chat") or {}).get("id", ""))
                if not chat_id:
                    continue
                subs = load_subscribers()
                if text.startswith("/start"):
                    if chat_id not in subs:
                        subs.append(chat_id)
                        save_subscribers(subs)
                    reply = "Subscribed. You'll get the daily AI digest."
                elif text.startswith("/stop"):
                    if chat_id in subs:
                        subs = [c for c in subs if c != chat_id]
                        save_subscribers(subs)
                    reply = "Unsubscribed."
                else:
                    continue
                try:
                    requests.post(TG_API.format(token=token, method="sendMessage"),
                                  json={"chat_id": chat_id, "text": reply}, timeout=15)
                except Exception as e:
                    print(f"[reply err] {e}", file=sys.stderr)
        except KeyboardInterrupt:
            print("\nBye.", file=sys.stderr)
            return
        except Exception as e:
            print(f"[poll err] {e}", file=sys.stderr)
            time.sleep(3)


def main():
    load_env()
    p = argparse.ArgumentParser()
    p.add_argument("--send", action="store_true")
    p.add_argument("--poll", action="store_true")
    p.add_argument("--date", default=dt.date.today().isoformat())
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    if a.send:
        cmd_send(a.date, a.dry_run)
    elif a.poll:
        cmd_poll()
    else:
        p.print_help()


if __name__ == "__main__":
    main()

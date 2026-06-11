# Source Registry — Validation Report (2026-04-18)

## RSS validation: 26 URLs tested

**Results: 19 work, 7 broken.**

### ✅ Working (19)

| Source | Items | Notes |
|---|---|---|
| Import AI | 1 | (Substack, full item is huge) |
| Interconnects | 5 | |
| Simon Willison | 30 | near-daily |
| One Useful Thing | 2 | weekly |
| AI Snake Oil | 1 | |
| Ahead of AI | 15 | |
| Chip Huyen | 10 | |
| Latent Space | 13 | |
| Last Week in AI | 9 | |
| Semianalysis | 10 | free preview |
| OpenAI Blog | 940 | moved to `/news/rss.xml` |
| DeepMind | 1 | XML valid |
| Hugging Face | 766 | |
| HN AI filter | 20 | |
| HN arxiv | 10 | |
| arXiv cs.LG | 265 | |
| r/LocalLLaMA | 1 | RSS truncates hard |
| r/MachineLearning | 1 | same |
| GitHub trending | 15 | |
| Qwen (added) | 44 | |
| Stanford CRFM (added) | 10 | |
| BAIR (added) | 10 | |
| Stratechery (fixed URL) | 10 | |

### ❌ Broken (7), action taken

| Source | Original URL | Status | Fix |
|---|---|---|---|
| The Batch | `deeplearning.ai/the-batch/feed/` | 404 | No RSS exists — scrape or email ingest |
| Stratechery | `/feed/articles/` | 404 | Use `/feed/` (paywalled preview, 10 items) |
| Transformer Circuits | `/feed.xml` | 403 | No RSS — scrape index |
| RSSHub Anthropic | `rsshub.app/anthropic/news` | 403 | rsshub.app blocked — scrape directly |
| Meta AI | `ai.meta.com/blog/rss/` | 404 | Scrape `/blog/` |
| arXiv cs.CL | `rss.arxiv.org` | empty (892B) | Use `export.arxiv.org` |
| arXiv cs.AI | `rss.arxiv.org` | empty (892B) | Use `export.arxiv.org` |

### Other labs tested, no RSS found
DeepSeek, Moonshot/Kimi, Epoch AI, METR, LMSYS, Apollo Research, HuggingFace /papers.
→ All added with `scrape_url` instead.

---

## Registry v2 changes (from critique)

**Removed (7 Twitter dupes):**
karpathy, fchollet, jeremyphoward, _jasonwei, NeelNanda5, dwarkesh_sp, swyx.
All covered by their blogs/YouTube already.

**Removed (subreddits/aggregators):**
- r/OpenAI (hype tax, lab_blogs covers announcements)
- r/LangChain (framework faded)
- Alphasignal (redundant aggregator)
- Fireship (admitted "not a learning source")
- Bluesky crossposts of simonw, emollick

**Added (whole new categories):**
- **Chinese labs**: Qwen ✅, DeepSeek, Moonshot, Z.ai (closes 24-48h lag on Chinese releases)
- **Academic labs**: Stanford CRFM ✅, BAIR ✅
- **Evaluations**: LMSYS, Artificial Analysis, METR, Epoch AI, Apollo, HF daily papers

---

## Build-step decision

**Option B: build `probe.py` first.** ~80 lines, reads `sources.yaml`, dumps every working RSS to `raw/YYYY-MM-DD.jsonl`. Measures real volume before filter design.

**Exit criterion:** 3 days of raw dumps → freeze probe → design filter using JSONL as fixture.

**Biggest risk:** probe.py becomes load-bearing. Mitigation: hard 5-commit budget.

---

## Known gaps still in v2

- **Non-RSS sources** (The Batch, Anthropic, Meta AI, Transformer Circuits, all Chinese labs, all evaluations) need a `scrape_*` ingester. Design during probe phase.
- **arXiv cs.CL + cs.AI** currently return empty feeds. Retry in a day; if still empty, use the Atom API (`export.arxiv.org/api/query`).
- **Twitter** still has no free solution. Accept that loss for v1.

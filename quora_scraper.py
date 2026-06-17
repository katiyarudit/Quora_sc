"""
LPU Quora Scraper — DuckDuckGo Version
========================================
Uses DuckDuckGo (no API key, no blocking) to find Quora posts about LPU.
Outputs ONLY negative posts and admission leads.

SETUP:
  pip install requests textblob beautifulsoup4 duckduckgo-search
  python -m textblob.download_corpora

RUN:
  python quora_scraper.py
  python quora_scraper.py --schedule
"""

import time
import argparse
import csv
import os
import re
from datetime import datetime
from textblob import TextBlob
try:
    from ddgs import DDGS
except ImportError:
    from duckduckgo_search import DDGS

# ─────────────────────────────────────────────
#  CONFIGURATION
# ─────────────────────────────────────────────

SEARCH_QUERIES = [
    "site:quora.com LPU university fake scam 2026",
    "site:quora.com LPU placement bad review 2026",
    "site:quora.com Lovely Professional University negative",
    "site:quora.com LPU university worst experience",
    "site:quora.com should I join LPU university 2026",
    "site:quora.com LPU or which college better 2026",
    "site:quora.com is LPU worth it admission 2026",
    "site:quora.com LPU vs college which is better 2026",
    "site:quora.com LPU fees hostel experience review",
    "site:quora.com is LPU good for btech mba 2026",
]

RESULTS_PER_QUERY = 8
SCHEDULE_HOURS    = 24

# ─────────────────────────────────────────────
#  LPU RELEVANCE CHECK
# ─────────────────────────────────────────────

LPU_KEYWORDS = [
    "lpu", "lovely professional", "lovely professional university",
    "lpu jalandhar", "lpu fees", "lpu placement", "lpu hostel",
    "lpu campus", "lpu admission", "lpu ranking", "lpu degree",
    "lpu fake", "lpu scam", "lpu review", "lpu college",
    "lpu btech", "lpu mba", "lpu mca", "lpu cse", "lpu engineering",
]

def is_lpu_related(text: str) -> bool:
    t = text.lower()
    return any(kw in t for kw in LPU_KEYWORDS)

# ─────────────────────────────────────────────
#  CATEGORY + SCORING
# ─────────────────────────────────────────────

NEGATIVE_KEYWORDS = [
    "fake", "scam", "fraud", "worst", "terrible", "bad", "useless",
    "waste", "cheat", "lie", "lied", "trap", "avoid", "horrible",
    "pathetic", "disaster", "beware", "warning", "overrated",
    "rip off", "ripoff", "poor", "substandard", "no placement",
    "fake ranking", "not good", "dont go", "don't go", "stay away",
    "regret", "disappointed", "misleading", "false", "not worth",
    "waste of money", "degree worthless", "low quality", "refund",
    "cheated", "exploiting", "blacklisted", "not accredited",
]

ADMISSION_KEYWORDS = [
    "should i join", "should i take admission", "is lpu good",
    "thinking of joining", "planning to join", "want to join",
    "considering lpu", "lpu or", "or lpu", "help me choose",
    "which college", "which university", "admission in lpu",
    "lpu worth it", "is lpu worth", "lpu for btech", "lpu for mba",
    "confused between", "lpu vs", "vs lpu", "anyone from lpu",
    "reviews about lpu", "experience at lpu", "suggest", "advice",
    "joining lpu", "fresher lpu", "first year lpu", "recommend",
]

def detect_category(text: str):
    t        = text.lower()
    neg_hits = sum(1 for kw in NEGATIVE_KEYWORDS if kw in t)
    adm_hits = sum(1 for kw in ADMISSION_KEYWORDS if kw in t)
    is_q     = "?" in text

    if adm_hits >= 1 or (is_q and any(w in t for w in ["lpu", "college", "join", "admission"])):
        if neg_hits <= 1:
            return "ADMISSION_LEAD"
    if neg_hits >= 1:
        return "NEGATIVE"
    return None

def score_negativity(text: str):
    t         = text.lower()
    polarity  = TextBlob(text).sentiment.polarity
    hits      = sum(1 for kw in NEGATIVE_KEYWORDS if kw in t)
    pol_score = round((1 - polarity) / 2 * 5, 1)
    kw_score  = min(hits * 1.0, 5)
    total     = min(round(pol_score + kw_score), 10)
    if total >= 7:   label = "Very Negative"
    elif total >= 4: label = "Moderately Negative"
    elif total >= 2: label = "Slightly Negative"
    else:            label = "Neutral"
    return total, label

def lead_score(text: str) -> str:
    t    = text.lower()
    hot  = ["should i join", "lpu or", "or lpu", "lpu vs", "vs lpu",
            "thinking of joining", "planning to join", "confused between"]
    warm = ["is lpu good", "lpu worth", "reviews about lpu", "experience at lpu"]
    if any(kw in t for kw in hot):  return "HOT LEAD"
    if any(kw in t for kw in warm): return "WARM LEAD"
    return "COLD LEAD"

def get_action(category: str, neg_score: int) -> str:
    if category == "NEGATIVE":
        if neg_score >= 7: return "URGENT: Reply + escalate to team"
        if neg_score >= 4: return "Reply with correct information"
        return "Monitor"
    if category == "ADMISSION_LEAD":
        return "Engage: Answer question, share LPU strengths"
    return "Monitor"

def extract_username(url: str) -> str:
    match = re.search(r"quora\.com/profile/([^/?#]+)", url)
    if match:
        return match.group(1).replace("-", " ")
    return "Unknown"


# ─────────────────────────────────────────────
#  DATE FILTER — current year only
# ─────────────────────────────────────────────

CURRENT_YEAR = str(datetime.now().year)   # "2026"

def is_recent(item: dict) -> bool:
    """
    Returns True if the result appears to be from the current year.
    Checks: DDG snippet date, URL, title, and content for year mentions.
    If no year is found at all, we KEEP it (better safe than sorry).
    """
    combined = f"{item.get('title','')} {item.get('content','')} {item.get('url','')}".lower()
    years_found = [y for y in ["2020","2021","2022","2023","2024","2025","2026"] if y in combined]
    if not years_found:
        return True   # no year mention — keep it
    return CURRENT_YEAR in years_found

# ─────────────────────────────────────────────
#  DUCKDUCKGO SCRAPER
# ─────────────────────────────────────────────

def search_ddg(query: str) -> list:
    results = []
    try:
        with DDGS() as ddgs:
            for r in ddgs.text(query, max_results=RESULTS_PER_QUERY):
                # Only keep quora.com links
                if "quora.com" not in r.get("href", ""):
                    continue
                results.append({
                    "title":    r.get("title", ""),
                    "content":  r.get("body", ""),
                    "url":      r.get("href", ""),
                    "username": extract_username(r.get("href", "")),
                })
    except Exception as e:
        print(f"  Warning: DDG search failed for '{query}': {e}")
    return results

# ─────────────────────────────────────────────
#  MAIN SCRAPER
# ─────────────────────────────────────────────

def scrape_all() -> dict:
    seen      = set()
    negatives = []
    leads     = []
    skipped   = 0

    for query in SEARCH_QUERIES:
        print(f"  Searching: '{query}' ...")
        results = search_ddg(query)
        time.sleep(3)   # polite delay

        for item in results:
            url  = item["url"]
            full = f"{item['title']} {item['content']}"

            if url in seen:
                continue
            seen.add(url)

            # Skip old/past year results
            if not is_recent(item):
                skipped += 1
                continue

            if not is_lpu_related(full):
                skipped += 1
                continue

            category = detect_category(full)
            if category is None:
                skipped += 1
                continue

            neg_score, neg_label = score_negativity(full)

            row = {
                "scraped_at":       datetime.now().strftime("%d %b %Y %H:%M"),
                "category":         category,
                "platform":         "Quora",
                "username":         item["username"],
                "title":            item["title"],
                "content_preview":  item["content"][:400],
                "url":              url,
                "negativity_score": neg_score,
                "negativity_label": neg_label,
                "lead_strength":    lead_score(full) if category == "ADMISSION_LEAD" else "",
                "search_query":     query,
                "suggested_action": get_action(category, neg_score),
            }

            if category == "NEGATIVE":
                negatives.append(row)
            elif category == "ADMISSION_LEAD":
                leads.append(row)

    negatives.sort(key=lambda x: x["negativity_score"], reverse=True)

    print(f"\n  Skipped {skipped} unrelated/neutral posts.")
    print(f"  🔴 Negative posts found : {len(negatives)}")
    print(f"  🎯 Admission leads found: {len(leads)}")

    return {"NEGATIVE": negatives, "ADMISSION_LEAD": leads}

# ─────────────────────────────────────────────
#  EXPORT
# ─────────────────────────────────────────────

# Fixed output — always overwrite same files
OUTPUT_FOLDER  = "LPU_Quora_Monitor"
NEGATIVE_FILE  = "negative_posts.csv"
ADMISSION_FILE = "admission_leads.csv"

def save_csvs(data: dict):
    os.makedirs(OUTPUT_FOLDER, exist_ok=True)

    file_map = {
        "NEGATIVE":       NEGATIVE_FILE,
        "ADMISSION_LEAD": ADMISSION_FILE,
    }

    empty_headers = [
        "scraped_at","category","platform","username","title",
        "content_preview","url","negativity_score","negativity_label",
        "lead_strength","search_query","suggested_action"
    ]

    for cat, rows in data.items():
        fpath = os.path.join(OUTPUT_FOLDER, file_map[cat])
        if not rows:
            with open(fpath, "w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(empty_headers)
            print(f"  No {cat} posts — file cleared.")
            continue
        with open(fpath, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        print(f"  Overwritten: {fpath} ({len(rows)} rows)")

    # Save last updated info
    with open(os.path.join(OUTPUT_FOLDER, "last_updated.txt"), "w") as f:
        ts = datetime.now().strftime("%d %b %Y %H:%M")
        f.write("Last scraped : " + ts + "\n")
        neg = len(data.get("NEGATIVE", []))
        f.write("Negative     : " + str(neg) + " posts\n")
        adm = len(data.get("ADMISSION_LEAD", []))
        f.write("Leads        : " + str(adm) + " posts\n")

    print("  Always saved to: " + OUTPUT_FOLDER + "/")
    print("  negative_posts.csv and admission_leads.csv are overwritten each run.")



# ─────────────────────────────────────────────
#  MAIN
# ─────────────────────────────────────────────

def run():
    print(f"\n{'='*56}")
    print(f"  LPU Quora Monitor — {datetime.now().strftime('%d %b %Y %H:%M')}")
    print(f"{'='*56}")
    print("\n[1/2] Scraping via DuckDuckGo → Quora...")
    data  = scrape_all()
    total = sum(len(v) for v in data.values())
    print("\n[2/2] Saving results...")
    if total == 0:
        print("  Nothing found. Try again in a few minutes (DDG rate limits occasionally).")
        return
    save_csvs(data)
    print("\nDone!\n")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--schedule", action="store_true",
                        help=f"Auto-run every {SCHEDULE_HOURS} hours")
    args = parser.parse_args()

    if args.schedule:
        print(f"Scheduled mode: every {SCHEDULE_HOURS}h. Ctrl+C to stop.")
        while True:
            run()
            print(f"Sleeping {SCHEDULE_HOURS} hours...")
            time.sleep(SCHEDULE_HOURS * 3600)
    else:
        run()
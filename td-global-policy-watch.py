#!/usr/bin/env python3
"""
td-global-policy-watch.py

Worldwide adoption-policy signal watcher for Thoughtless Delineation.

Two tiers:

1. NEWS SIGNAL (broad, worldwide) — runs a matrix of topic x jurisdiction
   queries against Google News RSS (no API key required, works for any
   country Google indexes news for). This is signal detection, not a
   verified legislative tracker: it surfaces candidate developments across
   sealed/original birth certificate law, forced adoption inquiries and
   apologies, intercountry adoption policy, adoption agency investigations,
   and related topics, across AU/US/GB/CA/NZ/IE by default (edit
   JURISDICTIONS below to add more).

2. SPECIFIC BILL TRACKING (narrow, verified) — for bills you're actively
   tracking with an official status page (currently: US state legislatures
   via leginfo-style pages, starting with CA SB 381). This tier is the same
   verified mechanism as td-bill-watcher.py, folded in here so one run
   covers both breadth (tier 1) and precision (tier 2).

Designed to run on GitHub Actions on a schedule -- NOT dependent on your
Mac being on. State is committed back to the repo each run, and any new
finding opens or updates a GitHub Issue (which GitHub emails you about
automatically, no extra notification setup needed).

Can still be run locally / manually for testing:
    python3 td-global-policy-watch.py
    python3 td-global-policy-watch.py --dry-run    (don't write state or open issues)
"""

import json
import os
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.request import Request, urlopen

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(SCRIPT_DIR, "state", "seen-news-items.json")
BILLS_CONFIG_PATH = os.path.join(SCRIPT_DIR, "state", "bills-config.json")
BILLS_STATE_PATH = os.path.join(SCRIPT_DIR, "state", "bills-state.json")
DIGEST_PATH = os.path.join(SCRIPT_DIR, "latest-digest.md")
MECHANISM_REPORT_PATH = os.path.join(SCRIPT_DIR, "mechanism-analysis.md")

# ---------------------------------------------------------------------------
# TIER 1 CONFIG — broad worldwide news signal
# ---------------------------------------------------------------------------

# (label shown in the digest, Google News query). Quote exact phrases: loose
# words matched stray-animal and tax stories. The date limit is added in
# fetch_news(); without it Google returns mostly old stories.
TOPICS = [
    ("Birth certificates", '"original birth certificate" adoptee'),
    ("Adoption records", '"adoption records" (sealed OR closed OR unsealed OR access)'),
    ("Forced adoption", '"forced adoption" (inquiry OR investigation OR archive OR survivors)'),
    ("Forced adoption", '"forced adoption" (apology OR redress OR compensation)'),
    ("Adoptee rights", "adoptee (rights OR law OR bill OR legislation)"),
    ("Intercountry adoption", '"intercountry adoption" OR "international adoption" OR "overseas adoption"'),
    ("Agency investigations", '"adoption agency" (fraud OR investigation OR lawsuit OR trafficking)'),
    ("Birth parent records", '("birth parent" OR "birth mother") (registry OR records) adoption'),
    ("Adoptee citizenship", "adoptee (citizenship OR deportation OR deported)"),
    ("Korean adoption", 'Korean adoptee OR "Korean adoptees"'),
    ("Child protection", '"child protection" (adoption OR Aboriginal OR Indigenous) (reforms OR bill OR review)'),
    ("Mother and baby homes", '"mother and baby" (homes OR home) (redress OR records OR survivors)'),
    ("Child trafficking", '(baby OR newborn) (trafficking OR "sold") adoption'),
    ("Stolen Generations", '"stolen generations" (redress OR removal OR records)'),
    ("Education and training", 'adoption (training OR curriculum OR guidelines) ("social workers" OR counsellors OR adoptees)'),
]

# (hl, gl) pairs -- language/country codes Google News RSS expects.
# Add more jurisdictions here as needed.
JURISDICTIONS = [
    ("en-AU", "AU"),
    ("en-US", "US"),
    ("en-GB", "GB"),
    ("en-CA", "CA"),
    ("en-NZ", "NZ"),
    ("en-IE", "IE"),
]

# A headline must match RELEVANT and must not match any NOISE_PATTERNS.
# This is a headline check only: extend either list as gaps or junk show up.
RELEVANT = re.compile(
    r"\badopt(ee|ees|ion|ions|ed|ive|ing)\b|original birth certificate|"
    r"\bbirth (mother|father|parent|famil)|mother.and.baby|\bTuam\b|Bessborough|Magdalene|"
    r"stolen generations?|child(ren)?('s)? (protection|safety|removal)|child removals|"
    r"separate\w* children|children from their famil|child laws|"
    r"stolen (bab|child)|(baby|babies|child|children|newborn)[- ](sell|sold|traffick)|"
    r"(sell|traffick)\w* (a |of |indian )*(bab|child|newborn)|Missionaries of Charity",
    re.IGNORECASE,
)
NOISE_PATTERNS = [
    r"\b(pets?|dogs?|cats?|pups?|puppy|puppies|kittens?|chihuahuas?|animals?|turtles?)\b",
    r"\b(AI|cloud|tech|technology|software|EV|crypto|digital) adoption\b",
    r"\badopted (decision|budget|plan|resolution)\b",
    r"\bobituary\b",
    r"\bMiley Cyrus\b",
]

# "Adopted" usually means "passed" or "took up" in news headlines. It counts
# only when the headline also mentions a person; otherwise it is removed before
# the RELEVANT check, so any other adoption term still keeps the headline.
PEOPLE = re.compile(
    r"\b(child(ren)?|kids?|boys?|girls?|bab(y|ies)|infants?|newborns?|sons?|daughters?|"
    r"siblings?|twins|orphans?|parents?|mothers?|fathers?|mum|mom|famil(y|ies)|foster|"
    r"man|men|woman|women)\b",
    re.IGNORECASE,
)

MAX_ITEMS_PER_QUERY = 40  # keep it bounded per query
RECENCY_WINDOW_DAYS = 14  # only alert on items published within this window
MAX_ISSUE_BODY_CHARS = 60000  # stay safely under GitHub's 65536 limit


def parse_pub_date(pub_date_str: str):
    """Parse RFC 822-style pubDate from Google News RSS. Returns None on failure."""
    from email.utils import parsedate_to_datetime
    try:
        dt = parsedate_to_datetime(pub_date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def is_recent(pub_date_str: str, window_days: int = RECENCY_WINDOW_DAYS) -> bool:
    dt = parse_pub_date(pub_date_str)
    if dt is None:
        return False  # unparseable date -- treat as not-recent rather than risk false alerts
    age = datetime.now(timezone.utc) - dt
    return age.days <= window_days


def log(line: str):
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    print(f"[{ts}] {line}")


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path) as f:
        content = f.read()
    if not content.strip():
        raise ValueError(
            f"{path} exists but is empty. This usually means a file copy didn't "
            f"actually transfer content (0 bytes). Check with: wc -c {path}"
        )
    try:
        return json.loads(content)
    except json.JSONDecodeError as e:
        raise ValueError(f"{path} is not valid JSON: {e}") from e


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=2)


def is_noise(title: str) -> bool:
    return any(re.search(p, title, re.IGNORECASE) for p in NOISE_PATTERNS)


def is_relevant(title: str) -> bool:
    text = title if PEOPLE.search(title) else re.sub(r"\badopted\b", " ", title, flags=re.IGNORECASE)
    return bool(RELEVANT.search(text)) and not is_noise(title)


def split_title(title: str, source: str) -> str:
    """Google appends ' - Outlet' to every headline; the outlet has its own column."""
    suffix = f" - {source}"
    return title[: -len(suffix)].strip() if source and title.endswith(suffix) else title


def title_key(title: str) -> str:
    """Same story, different link: compare headlines without case or punctuation."""
    return re.sub(r"[^\w]+", " ", title.lower()).strip()


def fetch_news(label: str, query: str, hl: str, gl: str):
    """Returns a list of relevant items, or None if the search itself failed."""
    lang = hl.split("-")[0]
    q = urllib.parse.quote(f"{query} when:{RECENCY_WINDOW_DAYS}d")
    url = f"https://news.google.com/rss/search?q={q}&hl={hl}&gl={gl}&ceid={gl}:{lang}"
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 (TD-Global-Policy-Watch/1.0)"})
    xml_text = None
    for attempt in (1, 2):
        try:
            with urlopen(req, timeout=30) as resp:
                xml_text = resp.read().decode("utf-8", errors="replace")
            break
        except Exception as e:
            log(f"  ERROR fetching '{query}' [{gl}], attempt {attempt}: {e}")
            if attempt == 1:
                time.sleep(3)
    if xml_text is None:
        return None

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        log(f"  ERROR parsing '{query}' [{gl}]: {e}")
        return None

    items = []
    for item in root.findall(".//item")[:MAX_ITEMS_PER_QUERY]:
        title = (item.find("title").text or "").strip()
        link = (item.find("link").text or "").strip()
        pub_date = (item.find("pubDate").text or "").strip()
        source_el = item.find("source")
        source = source_el.text.strip() if source_el is not None and source_el.text else ""
        title = split_title(title, source)
        if not is_relevant(title):
            continue
        items.append({
            "title": title,
            "link": link,
            "pub_date": pub_date,
            "source": source,
            "topic": label,
            "jurisdiction": gl,
        })
    return items


def run_news_scan(seen: dict):
    """Returns (new and recent items, number of searches that failed).
    Every relevant item is recorded as seen regardless of age, so a stale
    story resurfacing in the feed never triggers an alert later. The same
    headline found through another edition or link counts once.
    """
    new_items, failed = [], 0
    seen_titles = {title_key(v["title"]) for v in seen.values()}
    # Entries saved before December 2026 kept the outlet on the end of the title.
    seen_titles |= {title_key(v["title"].rsplit(" - ", 1)[0]) for v in seen.values()}
    for label, query in TOPICS:
        for hl, gl in JURISDICTIONS:
            items = fetch_news(label, query, hl, gl)
            if items is None:
                failed += 1
                continue
            for it in items:
                link, key = it["link"], title_key(it["title"])
                if link in seen:
                    continue
                duplicate = key in seen_titles
                seen_titles.add(key)
                seen[link] = {
                    "title": it["title"],
                    "first_seen": datetime.now(timezone.utc).isoformat(),
                    "topic": label,
                    "jurisdiction": gl,
                    "pub_date": it["pub_date"],
                }
                if not duplicate and is_recent(it["pub_date"]):
                    new_items.append(it)
    return new_items, failed


# ---------------------------------------------------------------------------
# TIER 2 — specific bill tracking (same mechanism as td-bill-watcher.py)
# ---------------------------------------------------------------------------

LEGINFO_URL = "https://leginfo.legislature.ca.gov/faces/billStatusClient.xhtml?bill_id={bill_id}"


def fetch_ca_bill_status(bill_id: str) -> dict:
    url = LEGINFO_URL.format(bill_id=bill_id)
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 (TD-Global-Policy-Watch/1.0)"})
    with urlopen(req, timeout=30) as resp:
        html = resp.read().decode("utf-8", errors="replace")
    history_match = re.search(
        r'id="billhistory".*?<tbody>\s*<tr>\s*<td[^>]*>([^<]+)</td>\s*<td>([^<]+)</td>',
        html, re.DOTALL,
    )
    latest_date = history_match.group(1).strip() if history_match else None
    latest_action = re.sub(r"\s+", " ", history_match.group(2)).strip() if history_match else None
    return {"latest_date": latest_date, "latest_action": latest_action, "source_url": url}


def run_bill_checks():
    """Returns (change events, labels of bills whose status could not be read)."""
    config = load_json(BILLS_CONFIG_PATH, {"bills": []})
    state = load_json(BILLS_STATE_PATH, {})
    changes, unchecked = [], []
    for entry in config.get("bills", []):
        bill_id, label, jurisdiction = entry["bill_id"], entry["label"], entry.get("jurisdiction", "US-CA")
        if entry.get("closed"):
            continue  # finished bill: bills-state.json holds its final status
        try:
            if jurisdiction.startswith("US-"):
                current = fetch_ca_bill_status(bill_id)  # currently: CA-pattern leginfo sites
            else:
                log(f"  skip {label}: jurisdiction '{jurisdiction}' has no tracker implemented yet")
                continue
        except Exception as e:
            log(f"  ERROR checking {label}: {e}")
            unchecked.append(label)
            continue
        if not current.get("latest_action"):
            log(f"  ERROR reading {label}: page layout not recognised")
            unchecked.append(label)
            continue

        previous = state.get(bill_id)
        if previous is None or (previous.get("latest_date"), previous.get("latest_action")) != \
                (current.get("latest_date"), current.get("latest_action")):
            if previous is not None:
                changes.append({
                    "label": label, "bill_id": bill_id,
                    "was": f"{previous.get('latest_date')} — {previous.get('latest_action')}",
                    "now": f"{current.get('latest_date')} — {current.get('latest_action')}",
                    "source_url": current.get("source_url"),
                })
            state[bill_id] = current
    save_json(BILLS_STATE_PATH, state)
    return changes, unchecked


# ---------------------------------------------------------------------------
# Digest + GitHub Issue output
# ---------------------------------------------------------------------------

def build_mechanism_section() -> str:
    """Fold in the law comparison, if policy_evolution_analyzer.py produced one
    earlier in this run. Purely informational: it never decides whether an
    issue is opened. Returns "" if the file isn't there."""
    if not os.path.exists(MECHANISM_REPORT_PATH):
        return ""
    with open(MECHANISM_REPORT_PATH) as f:
        report = f.read().strip()
    return f"\n{report}\n" if report else ""


def md_cell(text: str) -> str:
    """Make feed text safe inside a Markdown table cell or link label."""
    text = re.sub(r"\s+", " ", text or "").replace("\\", "\\\\")
    text = text.replace("<", "&lt;").replace(">", "&gt;").replace("@", "&#64;")
    return re.sub(r"([|\[\]*_`])", r"\\\1", text)


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def build_digest(new_news_items: list, bill_changes: list, failed: int = 0, unchecked: list = ()) -> str:
    now = datetime.now(timezone.utc)
    leads = f"{plural(len(new_news_items), 'new lead')} to check" if new_news_items else "No new leads this run"
    if bill_changes:
        bills = f"{plural(len(bill_changes), 'change')} to tracked bills"
    elif unchecked:
        bills = "Tracked bills could not be checked this run"
    else:
        bills = "No change to tracked bills"
    lines = [
        "# Policy digest", "",
        f"{now.day} {now:%B %Y, %H:%M} UTC · Unverified news leads", "",
        f"**{leads}. {bills}.**", "",
    ]
    if failed:
        total = len(TOPICS) * len(JURISDICTIONS)
        lines += [f"{failed} of {total} news searches failed this run, so leads may be missing.", ""]

    if new_news_items:
        lines += ["## News leads", "", "Check each one at its source before citing it.", "",
                  "| Headline | Source | Published | Topic |", "| --- | --- | --- | --- |"]
        for it in sorted(new_news_items, key=lambda i: parse_pub_date(i["pub_date"]), reverse=True):
            d = parse_pub_date(it["pub_date"])
            lines.append(f"| [{md_cell(it['title'])}]({it['link']}) | {md_cell(it['source'])} "
                         f"| {d.day} {d:%b} | {it['topic']} |")
        lines.append("")
    else:
        repo = os.environ.get("GITHUB_REPOSITORY", "sbouel72/td-policy-watch")
        lines += [f"Earlier leads are in the [past digests](https://github.com/{repo}/issues?q=is%3Aissue).", ""]

    lines += ["## Tracked bills", ""]
    for c in bill_changes:
        lines += [f"**{c['label']}** has changed.", "", f"- Was: {c['was']}", f"- Now: {c['now']}", ""]
    state = load_json(BILLS_STATE_PATH, {})
    for b in load_json(BILLS_CONFIG_PATH, {"bills": []}).get("bills", []):
        cur = state.get(b["bill_id"])
        if cur:
            stale = "Not checked this run. Last known status: " if b["label"] in unchecked else ""
            lines += [f"**{b['label']}:** {stale}{cur.get('latest_action')} ({cur.get('latest_date')}). "
                      f"[Official status]({cur.get('source_url')})", ""]
    return "\n".join(lines) + build_mechanism_section()


def maybe_open_github_issue(digest: str, has_content: bool):
    """If running inside GitHub Actions with a token and there's new content,
    open an issue so a notification email goes out. No-ops otherwise.
    Truncates the body if needed -- GitHub's API rejects issue bodies over
    65536 characters; the full digest always remains in latest-digest.md
    regardless of what fits in the issue."""
    if not has_content:
        return
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")  # e.g. "sbouel72/td-policy-watch"
    if not token or not repo:
        log("  (not running in GitHub Actions with a token -- skipping issue creation, digest still written to file)")
        return
    import requests  # local import; only needed in this path

    body = digest
    if len(body) > MAX_ISSUE_BODY_CHARS:
        cutoff = body[:MAX_ISSUE_BODY_CHARS]
        # cut at the last full line so we don't split mid-item
        cutoff = cutoff.rsplit("\n", 1)[0]
        body = (
            cutoff
            + f"\n\n---\n_Truncated at {MAX_ISSUE_BODY_CHARS} characters "
              f"({len(digest)} total). Full digest: see latest-digest.md in the repo._"
        )

    url = f"https://api.github.com/repos/{repo}/issues"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    payload = {
        "title": f"TD Policy Watch — {datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
        "body": body,
        "labels": ["policy-watch"],
    }
    r = requests.post(url, headers=headers, json=payload, timeout=30)
    if r.status_code == 422 and "label" in r.text.lower():
        # label doesn't exist on repo yet -- retry once without it rather than losing the alert
        log("  label 'policy-watch' rejected, retrying without labels...")
        payload.pop("labels")
        r = requests.post(url, headers=headers, json=payload, timeout=30)
    if r.status_code >= 300:
        log(f"  ERROR opening GitHub issue: {r.status_code} {r.text[:300]}")
    else:
        log(f"  Opened issue: {r.json().get('html_url')}")


def main():
    dry_run = "--dry-run" in sys.argv

    log("Tier 1: worldwide news signal scan...")
    seen = load_json(STATE_PATH, {})
    new_news_items, failed = run_news_scan(seen)
    log(f"  {len(new_news_items)} new item(s) found, {failed} search(es) failed.")

    log("Tier 2: tracked bill status checks...")
    bill_changes, unchecked = run_bill_checks()
    log(f"  {len(bill_changes)} bill change(s) found.")

    digest = build_digest(new_news_items, bill_changes, failed, unchecked)
    with open(DIGEST_PATH, "w") as f:
        f.write(digest)
    log(f"Digest written to {DIGEST_PATH}")

    has_content = bool(new_news_items or bill_changes)

    if not dry_run:
        save_json(STATE_PATH, seen)
        maybe_open_github_issue(digest, has_content)
    else:
        log("(dry run -- state not saved, no issue opened)")

    print("\n" + digest)


if __name__ == "__main__":
    main()

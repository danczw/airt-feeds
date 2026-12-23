# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml"]
# ///
"""Fetch the sources in feeds.yaml and print items newer than the digest window.

  uv run scripts/fetch.py            all sources; GitHub ones read from cache/github.json
  uv run scripts/fetch.py --github   GitHub sources via REST (needs GH_TOKEN), writes cache/github.json
"""

import gzip
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "cache" / "github.json"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
NOW = datetime.now(timezone.utc)
ATTACK = re.compile(r"jailbreak|prompt[- ]injection|red[- ]team|backdoor|poison|extraction|adversarial|exfiltrat|attack", re.I)
AI = re.compile(r"\bLLMs?\b|language model|\bagent|\bVLMs?\b|vision[- ]language|multimodal|chatbot|foundation model|\bMLLMs?\b", re.I)
SECURITY = re.compile(ATTACK.pattern + r"|security|vulnerab|exploit|misuse|abuse|guardrail", re.I)
STRONG = re.compile(r"jailbreak|prompt[- ]injection|red[- ]team", re.I)


class FetchError(Exception):
    pass


def get(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        raise FetchError(str(e.code)) from None
    except Exception as e:  # DNS, timeout, TLS, proxy 403 on CONNECT
        raise FetchError(type(e).__name__ + ": " + str(e)[:80]) from None
    return gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body


def date(s):
    if not s:
        return None
    s = s.strip()
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            d = parsedate_to_datetime(s)
        except (TypeError, ValueError):
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def text(s, n=300):
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[:n] + "..."


def item(title, d, url, body="", id=None):
    return {"title": text(title, 200), "date": d.isoformat() if d else None, "url": url, "text": text(body), "id": id or url}


def feed_item(title, d, url, body, id):
    return {**item(title, d, url, body, id), "full": text(body, 100_000)}


def local(tag):
    return tag.rsplit("}", 1)[-1]


def kids(el):
    return {local(c.tag): c for c in el}


def parse_feed(raw):
    out = []
    for el in ET.fromstring(raw).iter():
        if local(el.tag) == "item":  # RSS
            k = kids(el)
            g = lambda n: (k[n].text or "") if n in k else ""
            out.append(feed_item(g("title"), date(g("pubDate") or g("date")), g("link").strip(),
                            max(g("description"), g("encoded"), key=len), g("guid").strip() or None))
        elif local(el.tag) == "entry":  # Atom
            k = kids(el)
            g = lambda n: (k[n].text or "") if n in k else ""
            link = next((c.get("href") for c in el if local(c.tag) == "link" and c.get("rel", "alternate") == "alternate"), "")
            out.append(feed_item(g("title"), date(g("published") or g("updated")), link, g("summary") or g("content"), g("id") or None))
    return out


def relevant(blob, attack=ATTACK):
    return bool(attack.search(blob) and AI.search(blob))


def fetch_feed(src, since):
    items, urls = [], set()
    for i in parse_feed(get(src["url"])):
        full = i.pop("full")
        if (i["date"] and date(i["date"]) < since) or i["url"] in urls:
            continue
        if src.get("filter") and not relevant(i["title"] + " " + full, SECURITY):
            continue
        urls.add(i["url"])
        items.append(i)
    return items


def page_date(url):
    raw = get(url).decode("utf-8", "replace")
    m = re.search(r'"datePublished"\s*:\s*"([^"]+)"|published_time\\?"[^>]*?content\\?"?[:=]\\?"([^"\\]+)', raw)
    return date(m.group(1) or m.group(2)) if m else None


def fetch_sitemap(src, since):
    root = ET.fromstring(get(src["url"]))
    out = []
    for u in root:
        k = kids(u)
        loc, mod = (k["loc"].text or "").strip(), date(k["lastmod"].text) if "lastmod" in k else None
        if not re.search(src["match"], loc) or (mod and mod < since):
            continue
        try:
            d = page_date(loc)
        except FetchError:
            d = None
        if d is None:
            out.append(item(loc.rsplit("/", 1)[-1].replace("-", " "), mod, loc, "no publish date on page; lastmod only"))
        elif d >= since:
            out.append(item(loc.rsplit("/", 1)[-1].replace("-", " "), d, loc))
    return out


def fetch_arxiv(src, since):
    base = src["url"].format(**{"from": since.strftime("%Y%m%d"), "to": NOW.strftime("%Y%m%d")})
    out, start = [], 0
    while True:
        raw = get(f"{base}&start={start}&max_results=200")
        entries = [e for e in ET.fromstring(raw) if local(e.tag) == "entry"]
        for e in entries:
            k = kids(e)
            title, abstract = k["title"].text or "", k["summary"].text or ""
            blob = title + " " + abstract
            if not relevant(blob):
                continue
            if re.search(r"federated", blob, re.I) and not STRONG.search(blob):
                continue
            out.append(item(title, date(k["published"].text), k["id"].text.strip(), abstract))
        if len(entries) < 200:
            return out
        start += 200
        time.sleep(3)


def fetch_odin(src, since):
    links = re.findall(r"\((https://0din\.ai/disclosures/[0-9a-f-]+\.md)\)", get(src["url"]).decode())
    out = []
    for url in dict.fromkeys(links):
        md = get(url, {"Accept": "text/markdown"}).decode("utf-8", "replace")
        m = re.search(r"## Published On\s+(\d{4}-\d{2}-\d{2})", md)
        d = date(m.group(1)) if m else None
        if d and d >= since:
            title = re.search(r"^# (.+)$", md, re.M)
            out.append(item(title.group(1) if title else url, d, url.removesuffix(".md"), md[:600]))
    return out


def gh(path):
    return json.loads(get("https://api.github.com" + path, {
        "Authorization": "Bearer " + os.environ["GH_TOKEN"], "Accept": "application/vnd.github+json"}))


def fetch_github(src, since):
    if src["kind"] == "releases":
        return [item(r["name"] or r["tag_name"], date(r["published_at"]), r["html_url"], (r["body"] or "")[:2000], r["html_url"])
                for r in gh(f"/repos/{src['repo']}/releases?per_page=20")
                if r["published_at"] and date(r["published_at"]) >= since and not r["draft"]]
    if src["kind"] == "commits":
        q = urllib.parse.urlencode({"since": since.isoformat(), "per_page": 100})
        return [item(c["commit"]["message"].split("\n", 1)[0], date(c["commit"]["committer"]["date"]), c["html_url"], "", c["sha"])
                for c in gh(f"/repos/{src['repo']}/commits?{q}")]
    q = urllib.parse.urlencode({"ecosystem": "pip", "affects": src["affects"], "published": ">=" + since.date().isoformat(), "per_page": 100})
    return [item(a["summary"], date(a["published_at"]), a["html_url"], a["description"], a["ghsa_id"])
            for a in gh(f"/advisories?{q}")]


def sources():
    return [s for group in yaml.safe_load((ROOT / "feeds.yaml").read_text()).values() for s in group]


def prefetch():
    since, data = NOW - timedelta(days=14), {"fetched_at": NOW.isoformat(), "items": {}, "errors": {}}
    for s in (s for s in sources() if s["type"] == "github"):
        try:
            data["items"][s["name"]] = fetch_github(s, since)
        except FetchError as e:
            data["errors"][s["name"]] = str(e)
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(data, indent=1) + "\n")
    print(f"{sum(map(len, data['items'].values()))} items, errors: {data['errors'] or 'none'}")


def main():
    state = json.loads((ROOT / "state.json").read_text())
    since = (date(state["last_run"]) or NOW - timedelta(days=7)) - timedelta(days=1)
    seen = set(state.get("seen", []))
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else None
    stale = not cache or NOW - date(cache["fetched_at"]) > timedelta(hours=24)
    fetchers = {"feed": fetch_feed, "sitemap": fetch_sitemap, "arxiv": fetch_arxiv, "odin": fetch_odin}
    results, missing = {}, {}
    for s in sources():
        try:
            if s["type"] == "github":
                if stale or s["name"] in cache["errors"]:
                    missing[s["name"]] = "cache stale" if stale else cache["errors"][s["name"]]
                    continue
                items = [i for i in cache["items"].get(s["name"], []) if date(i["date"]) >= since]
            else:
                items = fetchers[s["type"]](s, since)
        except (FetchError, ET.ParseError) as e:
            missing[s["name"]] = str(e) if isinstance(e, FetchError) else "unparseable response"
            continue
        results[s["name"]] = (s, [i for i in items if i["id"] not in seen])

    print(f"# Items since {since:%Y-%m-%dT%H:%MZ} (now {NOW:%Y-%m-%dT%H:%MZ})\n")
    for name, (s, items) in results.items():
        if not items:
            continue
        print(f"## {name} ({len(items)})" + (f"  [{s['note']}]" if s.get("note") else ""))
        for i in sorted(items, key=lambda i: i["date"] or "", reverse=True):
            print(f"- {(i['date'] or '?')[:10]} | {i['title']} | {i['url']} | id={i['id']}")
            if i["text"]:
                print(f"  {i['text']}")
        print()
    print("## No new items\n" + ", ".join(n for n, (_, i) in results.items() if not i) + "\n")
    print("## Not covered")
    for n, why in missing.items():
        print(f"- {n}: {why}")


if __name__ == "__main__":
    prefetch() if "--github" in sys.argv else main()

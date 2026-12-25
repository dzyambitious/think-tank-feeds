#!/usr/bin/env python3
"""
美国科技智库文章聚合抓取脚本
策略：官方 RSS → Google News site: 搜索 → Google News 机构名搜索
"""

import json
import os
import sys
import time
import datetime
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote

SCRIPT_DIR = Path(__file__).parent
ROOT_DIR = SCRIPT_DIR.parent
THINK_TANKS_FILE = SCRIPT_DIR / "think_tanks.json"
OUTPUT_FILE = ROOT_DIR / "feeds.json"

PER_FEED = 5     # 每家智库最多抓取文章数
TIMEOUT = 15     # curl 超时秒数
DELAY = 0.4      # 请求间隔秒数

UA = "Mozilla/5.0 (compatible; ThinkTankAggregator/1.0; +https://github.com)"


def curl_get(url, timeout=TIMEOUT):
    """用 curl 抓取 URL，避免 urllib 挂死。"""
    try:
        result = subprocess.run(
            [
                "curl", "-sL",
                "--max-time", str(timeout),
                "--connect-timeout", "8",
                "-H", f"User-Agent: {UA}",
                "-H", "Accept: application/rss+xml,application/atom+xml,text/xml,*/*",
                url,
            ],
            capture_output=True, text=True, timeout=timeout + 5,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout
        return None
    except Exception:
        return None


def parse_feed(xml_text, limit=PER_FEED):
    """解析 RSS 2.0 或 Atom，返回文章列表。"""
    articles = []
    if not xml_text:
        return articles

    # 去掉 BOM
    xml_text = xml_text.lstrip("﻿")

    # 尝试修剪到根元素之前的无效内容
    start = xml_text.find("<")
    if start > 0:
        xml_text = xml_text[start:]

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return articles

    # ── RSS 2.0 ──────────────────────────────────────────
    channel = root.find("channel")
    if channel is not None:
        for item in channel.findall("item")[:limit]:
            title_el = item.find("title")
            link_el  = item.find("link")
            pub_el   = item.find("pubDate")
            desc_el  = item.find("description")
            title = (title_el.text or "").strip() if title_el is not None else ""
            link  = (link_el.text  or "").strip() if link_el  is not None else ""
            pub   = (pub_el.text   or "").strip() if pub_el   is not None else ""
            desc  = (desc_el.text  or "").strip() if desc_el  is not None else ""
            if title and link:
                articles.append({"title": title, "link": link,
                                  "pubDate": pub, "description": desc[:300]})
        return articles

    # ── Atom ─────────────────────────────────────────────
    ATOM = "http://www.w3.org/2005/Atom"
    entries = root.findall(f"{{{ATOM}}}entry")
    if not entries:
        entries = root.findall("entry")
    for entry in entries[:limit]:
        title_el   = entry.find(f"{{{ATOM}}}title") or entry.find("title")
        link_el    = entry.find(f"{{{ATOM}}}link")  or entry.find("link")
        updated_el = entry.find(f"{{{ATOM}}}updated") or entry.find("updated")
        summary_el = entry.find(f"{{{ATOM}}}summary") or entry.find("summary")
        title = (title_el.text   or "").strip() if title_el   is not None else ""
        pub   = (updated_el.text or "").strip() if updated_el is not None else ""
        desc  = (summary_el.text or "").strip() if summary_el is not None else ""
        link  = ""
        if link_el is not None:
            link = link_el.get("href", "") or (link_el.text or "")
        if title and link:
            articles.append({"title": title.strip(), "link": link.strip(),
                              "pubDate": pub, "description": desc[:300]})
    return articles


def google_news_rss(query, limit=PER_FEED):
    """Google News RSS 搜索，返回文章列表。"""
    url = (
        "https://news.google.com/rss/search"
        f"?q={quote(query)}&hl=en-US&gl=US&ceid=US:en"
    )
    xml = curl_get(url)
    return parse_feed(xml, limit)


def fetch_one(tank):
    """抓取单家智库，返回 (articles, source_tag)。"""
    rss    = tank.get("rss", "")
    domain = tank.get("domain", "")
    name   = tank.get("name", "")

    # 1. 官方 RSS
    if rss:
        arts = parse_feed(curl_get(rss))
        if arts:
            return arts, "rss"

    # 2. Google News site: 搜索
    if domain:
        arts = google_news_rss(f"site:{domain}", limit=PER_FEED)
        if arts:
            return arts, "google-site"
        time.sleep(DELAY)

    # 3. Google News 机构名搜索
    if name:
        arts = google_news_rss(name, limit=PER_FEED)
        if arts:
            return arts, "google-name"

    return [], "none"


def main():
    with open(THINK_TANKS_FILE, "r", encoding="utf-8") as f:
        tanks = json.load(f)

    total = len(tanks)
    result_tanks = []
    ok_count = 0

    for i, tank in enumerate(tanks, 1):
        name = tank.get("name", "")
        print(f"[{i:3}/{total}] {name}", end=" ... ", flush=True)

        try:
            articles, source = fetch_one(tank)
        except Exception as e:
            articles, source = [], "error"
            print(f"ERROR: {e}", flush=True)
        else:
            status = f"✓ {len(articles)}条 ({source})" if articles else "✗ 0条"
            print(status, flush=True)

        if articles:
            ok_count += 1

        result_tanks.append({
            "id":          tank.get("id"),
            "name":        tank.get("name", ""),
            "name_zh":     tank.get("name_zh", ""),
            "category":    tank.get("category", ""),
            "category_zh": tank.get("category_zh", ""),
            "location":    tank.get("location", ""),
            "domain":      tank.get("domain", ""),
            "source":      source,
            "articles":    articles,
        })

        time.sleep(DELAY)

    output = {
        "updated": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total":   total,
        "with_articles": ok_count,
        "tanks":   result_tanks,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, separators=(",", ":"))

    print(f"\n完成：{ok_count}/{total} 家智库有内容，已写入 {OUTPUT_FILE}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
美国科技智库文章聚合抓取脚本
策略：官方 RSS → Google News site: 搜索 → Google News 机构名搜索
翻译：DeepSeek API 批量翻译文章标题为中文
"""

import json
import os
import sys
import time
import datetime
import subprocess
import xml.etree.ElementTree as ET
import urllib.request
import urllib.error
from pathlib import Path
from urllib.parse import quote

SCRIPT_DIR = Path(__file__).parent
ROOT_DIR = SCRIPT_DIR.parent
THINK_TANKS_FILE = SCRIPT_DIR / "think_tanks.json"
OUTPUT_FILE = ROOT_DIR / "feeds.json"

PER_FEED   = 5      # 每家智库最多抓取文章数
TIMEOUT    = 15     # curl 超时秒数
DELAY      = 0.4    # 请求间隔秒数
BATCH_SIZE = 50     # 每次翻译批次大小（DeepSeek 单次最多处理条数）

UA = "Mozilla/5.0 (compatible; ThinkTankAggregator/1.0)"

# DeepSeek API Key 从环境变量读取
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"


# ── 翻译 ───────────────────────────────────────────────
def translate_titles_batch(titles):
    """
    用 DeepSeek API 批量翻译标题列表，返回等长的中文标题列表。
    失败时返回原始标题。
    """
    if not DEEPSEEK_API_KEY or not titles:
        return titles

    numbered = "\n".join(f"{i+1}. {t}" for i, t in enumerate(titles))
    prompt = (
        "将以下英文标题逐条翻译成中文，保持原意简洁，"
        "不要加任何解释，只输出编号加翻译结果，格式和输入完全一致：\n\n"
        + numbered
    )

    payload = json.dumps({
        "model": "deepseek-chat",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
        "max_tokens": 2048,
    }).encode("utf-8")

    req = urllib.request.Request(
        DEEPSEEK_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"].strip()
    except Exception as e:
        print(f"  [翻译失败] {e}")
        return titles

    # 解析 "1. 标题\n2. 标题\n..."
    lines = content.strip().splitlines()
    result = list(titles)  # 默认用原标题
    for line in lines:
        line = line.strip()
        if not line:
            continue
        # 匹配 "数字. 内容" 或 "数字、内容"
        for sep in (". ", "、", ") ", "）"):
            if line[0].isdigit():
                dot = line.find(sep)
                if dot != -1:
                    try:
                        idx = int(line[:dot]) - 1
                        if 0 <= idx < len(result):
                            result[idx] = line[dot+len(sep):].strip()
                    except ValueError:
                        pass
                    break
    return result


def translate_all(tanks):
    """收集所有文章标题，批量翻译，写回。"""
    if not DEEPSEEK_API_KEY:
        print("未设置 DEEPSEEK_API_KEY，跳过翻译。")
        return

    # 收集 (tank_idx, art_idx, title)
    items = []
    for ti, tank in enumerate(tanks):
        for ai, art in enumerate(tank.get("articles", [])):
            items.append((ti, ai, art["title"]))

    total = len(items)
    if total == 0:
        return

    print(f"\n开始翻译 {total} 条标题（批次大小 {BATCH_SIZE}）...")
    for start in range(0, total, BATCH_SIZE):
        batch = items[start:start + BATCH_SIZE]
        titles = [b[2] for b in batch]
        translated = translate_titles_batch(titles)
        for (ti, ai, _), zh in zip(batch, translated):
            tanks[ti]["articles"][ai]["title_zh"] = zh
        end = min(start + BATCH_SIZE, total)
        print(f"  翻译进度：{end}/{total}")
        time.sleep(1)  # 避免触发速率限制

    print("翻译完成。")


# ── 抓取 ───────────────────────────────────────────────
def curl_get(url, timeout=TIMEOUT):
    try:
        result = subprocess.run(
            ["curl", "-sL", "--max-time", str(timeout),
             "--connect-timeout", "8",
             "-H", f"User-Agent: {UA}",
             "-H", "Accept: application/rss+xml,application/atom+xml,text/xml,*/*",
             url],
            capture_output=True, text=True, timeout=timeout + 5,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout
        return None
    except Exception:
        return None


def parse_feed(xml_text, limit=PER_FEED):
    articles = []
    if not xml_text:
        return articles
    xml_text = xml_text.lstrip("﻿")
    start = xml_text.find("<")
    if start > 0:
        xml_text = xml_text[start:]
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return articles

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
                articles.append({"title": title, "title_zh": "",
                                  "link": link, "pubDate": pub,
                                  "description": desc[:300]})
        return articles

    ATOM = "http://www.w3.org/2005/Atom"
    entries = root.findall(f"{{{ATOM}}}entry") or root.findall("entry")
    for entry in entries[:limit]:
        title_el   = entry.find(f"{{{ATOM}}}title")   or entry.find("title")
        link_el    = entry.find(f"{{{ATOM}}}link")     or entry.find("link")
        updated_el = entry.find(f"{{{ATOM}}}updated")  or entry.find("updated")
        summary_el = entry.find(f"{{{ATOM}}}summary")  or entry.find("summary")
        title = (title_el.text   or "").strip() if title_el   is not None else ""
        pub   = (updated_el.text or "").strip() if updated_el is not None else ""
        desc  = (summary_el.text or "").strip() if summary_el is not None else ""
        link  = ""
        if link_el is not None:
            link = link_el.get("href", "") or (link_el.text or "")
        if title and link:
            articles.append({"title": title.strip(), "title_zh": "",
                              "link": link.strip(), "pubDate": pub,
                              "description": desc[:300]})
    return articles


def google_news_rss(query, limit=PER_FEED):
    url = ("https://news.google.com/rss/search"
           f"?q={quote(query)}&hl=en-US&gl=US&ceid=US:en")
    return parse_feed(curl_get(url), limit)


def fetch_one(tank):
    rss    = tank.get("rss", "")
    domain = tank.get("domain", "")
    name   = tank.get("name", "")

    if rss:
        arts = parse_feed(curl_get(rss))
        if arts:
            return arts, "rss"

    if domain:
        arts = google_news_rss(f"site:{domain}")
        if arts:
            return arts, "google-site"
        time.sleep(DELAY)

    if name:
        arts = google_news_rss(name)
        if arts:
            return arts, "google-name"

    return [], "none"


def main():
    with open(THINK_TANKS_FILE, "r", encoding="utf-8") as f:
        tanks = json.load(f)

    total = len(tanks)
    result_tanks = []
    ok_count = 0

    # ── 1. 抓取 ──────────────────────────────────────
    for i, tank in enumerate(tanks, 1):
        name = tank.get("name", "")
        print(f"[{i:3}/{total}] {name}", end=" ... ", flush=True)
        try:
            articles, source = fetch_one(tank)
        except Exception as e:
            articles, source = [], "error"
            print(f"ERROR: {e}", flush=True)
        else:
            print(f"{'OK' if articles else '--'} {len(articles)}条 ({source})",
                  flush=True)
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

    # ── 2. 批量翻译标题 ──────────────────────────────
    translate_all(result_tanks)

    # ── 3. 写出 ──────────────────────────────────────
    output = {
        "updated":       datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total":         total,
        "with_articles": ok_count,
        "tanks":         result_tanks,
    }
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, separators=(",", ":"))

    print(f"\n完成：{ok_count}/{total} 家智库有内容，已写入 {OUTPUT_FILE}")


if __name__ == "__main__":
    main()

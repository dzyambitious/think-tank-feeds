#!/usr/bin/env python3
"""
美国科技智库历史文章档案爬取脚本 v2
支持250家智库，三种策略：
  A. sitemap：有完整 sitemap 的智库，可回溯到2016年
  B. rss：只有RSS的智库，抓取所有历史条目
  C. gnews：用 Google News 搜索补充历史（约2年内）
结果累积写入 archive.json，增量更新不重复。
"""

import json, time, subprocess, re, argparse, xml.etree.ElementTree as ET, os, tempfile
from pathlib import Path
from datetime import datetime
from urllib.parse import quote

SCRIPT_DIR   = Path(__file__).parent
ROOT_DIR     = SCRIPT_DIR.parent
ARCHIVE_FILE = ROOT_DIR / "archive.json"
TANKS_FILE   = SCRIPT_DIR / "think_tanks.json"

UA          = "Mozilla/5.0 (compatible; ThinkTankArchiver/1.0)"
DELAY       = 0.4
TIMEOUT     = 12
CUTOFF_YEAR = 2016
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")

# ── 有完整 sitemap 的智库配置 ─────────────────────────────
SITEMAP_CONFIGS = {
  "Brookings":       {"url":"https://www.brookings.edu/sitemap.xml",
                      "filter":["article-sitemap","research-sitemap","report-sitemap","blog-sitemap"],
                      "pat":r"/articles/|/research/|/reports?/|/blog/|/testimonies/|/essays/"},
  "CNAS":            {"url":"https://www.cnas.org/sitemap.xml",
                      "filter":["articlesMultimedia"],"pat":r"/publications/"},
  "CSET":            {"url":"https://cset.georgetown.edu/sitemap.xml",
                      "filter":["post-sitemap","page-sitemap"],"pat":r"/publication/|/research/|/article/"},
  "Wilson Center":   {"url":"https://www.wilsoncenter.org/sitemap.xml",
                      "filter":["post","page","publication"],"pat":r"/article/|/publication/|/report/"},
  "Pew Research":    {"url":"https://www.pewresearch.org/sitemap.xml",
                      "filter":["post-sitemap","fact-sheet","report"],"pat":r"/fact-sheet/|/report/|/article/|/short-read/"},
  "Atlantic Council":{"url":"https://www.atlanticcouncil.org/sitemap.xml",
                      "filter":["post-sitemap"],"pat":r"/blogs/|/reports/|/issue-briefs/|/comments/|/in-depth-research/"},
  "Hoover Institution":{"url":"https://www.hoover.org/sitemap.xml",
                      "filter":["research","essay","article","publication"],"pat":r"/research/|/profiles/fellows/"},
  "CFR":             {"url":"https://www.cfr.org/sitemap.xml",
                      "filter":["report","backgrounder","article","blog","expert-brief","interactives"],
                      "pat":r"/report/|/backgrounder/|/article/|/blog/|/expert-brief/"},
  "Belfer Center":   {"url":"https://www.belfercenter.org/sitemap.xml",
                      "filter":["publication","analysis","post"],"pat":r"/publication/|/analysis/"},
  "Brennan Center":  {"url":"https://www.brennancenter.org/sitemap.xml",
                      "filter":["analysis","article","report","post"],"pat":r"/our-work/|/research-reports/"},
  "PIIE":            {"url":"https://www.piie.com/sitemap.xml",
                      "filter":["publications","blogs"],"pat":r"/publications/|/blogs/|/research/"},
  "Mercatus Center": {"url":"https://www.mercatus.org/sitemap.xml",
                      "filter":["research","post","article"],"pat":r"/research/|/publications/|/commentary/"},
  "Niskanen Center": {"url":"https://www.niskanencenter.org/sitemap.xml",
                      "filter":["post-sitemap"],"pat":r"/\d{4}/|/publication/"},
  "Stimson Center":  {"url":"https://www.stimson.org/sitemap.xml",
                      "filter":["post","publication","article"],"pat":r"/publication/|/analysis/|/article/"},
  "AEI":             {"url":"https://www.aei.org/sitemap.xml",
                      "filter":["post","article","research"],"pat":r"/articles/|/research/|/publication/"},
  "RAND":            {"url":"https://www.rand.org/sitemap.xml",
                      "filter":["research_reports","tools_methods","perspectives","commentary","blog","testimony"],
                      "pat":r"/pubs/|/blog/|/commentary/|/testimony/"},
  "CSIS":            {"url":"https://www.csis.org/sitemap.xml",
                      "filter":["analysis","report","commentary","testimony","event"],"pat":r"/analysis/|/report/|/commentary/|/testimony/"},
  "Hudson Institute":{"url":"https://www.hudson.org/sitemap.xml",
                      "filter":["post","article","research"],"pat":r"/research/|/publications/|/articles/"},
  "FDD":             {"url":"https://www.fdd.org/sitemap.xml",
                      "filter":["post","analysis","report"],"pat":r"/analysis/|/reports/|/briefs/"},
  "Carnegie Endowment":{"url":"https://carnegieendowment.org/sitemap.xml",
                      "filter":["post","article","publication"],"pat":r"/\d{4}/|/publications/"},
  "New America":     {"url":"https://www.newamerica.org/sitemap.xml",
                      "filter":["post","article","report"],"pat":r"/\d{4}/|/research/|/publications/"},
  "R Street":        {"url":"https://www.rstreet.org/sitemap.xml",
                      "filter":["post","research","article"],"pat":r"/research/|/publications/|/\d{4}/"},
  "Lawfare":         {"url":"https://www.lawfaremedia.org/sitemap.xml",
                      "filter":["post","article"],"pat":r"/article/"},
  "Cato Institute":  {"url":"https://www.cato.org/sitemap.xml",
                      "filter":["publications","commentary","blog","testimony"],"pat":r"/publications/|/commentary/|/blog/|/testimony/"},
  "Heritage Foundation":{"url":"https://www.heritage.org/sitemap.xml",
                      "filter":["report","commentary","article"],"pat":r"/report/|/commentary/"},
  "Third Way":       {"url":"https://www.thirdway.org/sitemap.xml",
                      "filter":["post","memo","report"],"pat":r"/memo/|/report/|/article/|/\d{4}/"},
  "RFF":             {"url":"https://www.rff.org/sitemap.xml",
                      "filter":["post","publication","report"],"pat":r"/publications/|/research/|/\d{4}/"},
  "FPRI":            {"url":"https://www.fpri.org/sitemap.xml",
                      "filter":["post","article"],"pat":r"/article/|/publication/"},
  "Coin Center":     {"url":"https://www.coincenter.org/sitemap.xml",
                      "filter":["post","research"],"pat":r"/\d{4}/|/research/"},
  "Stanford HAI":    {"url":"https://hai.stanford.edu/sitemap.xml",
                      "filter":["post","article","research"],"pat":r"/\d{4}/|/research/|/news/"},
  "Aspen Institute": {"url":"https://www.aspeninstitute.org/sitemap.xml",
                      "filter":["post","article","publication"],"pat":r"/publications/|/blog-posts/|/\d{4}/"},
  "BPC":             {"url":"https://bipartisanpolicy.org/sitemap.xml",
                      "filter":["post","report","article"],"pat":r"/report/|/blog/|/\d{4}/"},
  "GMF":             {"url":"https://www.gmfus.org/sitemap.xml",
                      "filter":["post","article"],"pat":r"/\d{4}/|/article/|/publication/"},
  "NTI":             {"url":"https://www.nti.org/sitemap.xml",
                      "filter":["post","analysis","report"],"pat":r"/analysis/|/publication/|/\d{4}/"},
  "Breakthrough Institute":{"url":"https://thebreakthrough.org/sitemap.xml",
                      "filter":["post","article"],"pat":r"/issues/|/article/|/\d{4}/"},
  "EFF":             {"url":"https://www.eff.org/sitemap.xml",
                      "filter":["post","article"],"pat":r"/deeplinks/|/press/releases/|/\d{4}/"},
  "ITIF":            {"url":"https://itif.org/sitemap.xml",
                      "filter":["post","publication","report"],"pat":r"/publication/|/\d{4}/"},
  "FAS":             {"url":"https://fas.org/sitemap.xml",
                      "filter":["post","article"],"pat":r"/publication/|/article/|/blog/|/\d{4}/"},
  "CDT":             {"url":"https://cdt.org/sitemap.xml",
                      "filter":["post","article"],"pat":r"/insights/|/\d{4}/"},
  "Open Markets Institute":{"url":"https://openmarketsinstitute.org/sitemap.xml",
                      "filter":["post","article"],"pat":r"/\d{4}/|/publication/"},
  "CAP":             {"url":"https://www.americanprogress.org/sitemap.xml",
                      "filter":["article","report"],"pat":r"/article/|/issues/|/\d{4}/"},
  "RMI":             {"url":"https://rmi.org/sitemap.xml",
                      "filter":["post","insight","report"],"pat":r"/insight/|/\d{4}/"},
  "CEPA":            {"url":"https://cepa.org/sitemap.xml",
                      "filter":["post","article","publication"],"pat":r"/\d{4}/|/publication/"},
}

# ── 工具函数 ──────────────────────────────────────────────
def curl(url, timeout=TIMEOUT):
    try:
        r = subprocess.run(
            ["curl","-sL","--max-time",str(timeout),"--connect-timeout","7",
             "-H",f"User-Agent: {UA}", url],
            capture_output=True, text=True, timeout=timeout+5)
        return r.stdout if r.returncode==0 and r.stdout.strip() else ""
    except: return ""

def sitemap_urls(xml_text):
    urls  = re.findall(r'<loc>\s*([^<\s]+)\s*</loc>', xml_text)
    dates = re.findall(r'<lastmod>\s*([^<\s]+)\s*</lastmod>', xml_text)
    return [(u.strip(), d[:10] if i<len(dates) else "") for i,u in enumerate(urls) for d in [dates[i] if i<len(dates) else ""]]

def is_recent(date_str):
    if not date_str: return True
    try: return int(date_str[:4]) >= CUTOFF_YEAR
    except: return True

def extract_meta(html):
    title = ""
    og = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']{5,})', html, re.I)
    if og: title = og.group(1).strip()
    if not title:
        m = re.search(r'<title[^>]*>([^<]+)</title>', html, re.I)
        if m: title = m.group(1).strip()
    desc = ""
    og_d = re.search(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)', html, re.I)
    if og_d: desc = og_d.group(1).strip()
    if not desc:
        dm = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)', html, re.I)
        if dm: desc = dm.group(1).strip()
    pub = ""
    pm = re.search(r'"datePublished"\s*:\s*"([^"]{10,})"', html)
    if pm: pub = pm.group(1)[:10]
    if not pub:
        pm2 = re.search(r'article:published_time[^>]+content=["\']([^"\']{10,})', html, re.I)
        if pm2: pub = pm2.group(1)[:10]
    # 清理标题后缀
    for s in [" | Brookings"," - Brookings"," | CNAS"," - CNAS"," | RAND"," | CSIS",
              " | CFR"," | Atlantic Council"," | Wilson Center"," | PIIE"," | Hoover",
              " | Heritage Foundation"," | Cato Institute"," | AEI"," | Pew Research Center",
              " | Lawfare"," | FPRI"," | FDD"," | Hudson Institute"," | Carnegie"]:
        title = title.replace(s,"")
    return title.strip(), desc[:400].strip(), pub

def parse_rss_items(xml_text, limit=200):
    arts = []
    if not xml_text: return arts
    xml_text = xml_text.lstrip("﻿")
    s = xml_text.find("<")
    if s>0: xml_text=xml_text[s:]
    try: root = ET.fromstring(xml_text)
    except: return arts
    chan = root.find("channel")
    if chan:
        for item in chan.findall("item")[:limit]:
            def g(tag):
                el=item.find(tag); return (el.text or "").strip() if el is not None else ""
            title=g("title"); link=g("link")
            if title and link:
                desc = re.sub(r'<[^>]+>',' ',g("description")).strip()
                arts.append({"title":title,"title_zh":"","link":link,
                             "pubDate":g("pubDate")[:10],"description":desc[:400],"desc_zh":""})
    return arts

def gnews_archive(query, years=range(2016,2027), per_year=20):
    """用 Google News 搜索每年的文章"""
    arts = []
    for year in years:
        url = (f"https://news.google.com/rss/search?q={quote(query)}"
               f"+after:{year}-01-01+before:{year+1}-01-01"
               f"&hl=en-US&gl=US&ceid=US:en")
        xml = curl(url, 10)
        items = parse_rss_items(xml, per_year)
        arts.extend(items)
        time.sleep(DELAY)
    return arts

def load_archive():
    if ARCHIVE_FILE.exists():
        with open(ARCHIVE_FILE,"r",encoding="utf-8") as f:
            return json.load(f)
    return {"updated":"","total":0,"tanks":{}}

def save_archive(data):
    data["updated"] = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    data["total"] = sum(len(v.get("articles",[])) for v in data["tanks"].values())
    with open(ARCHIVE_FILE,"w",encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",",":"))

# ── DeepSeek 批量翻译档案标题 ──────────────────────────────
def translate_archive_titles(articles, batch_size=40):
    """翻译一批档案文章标题（最多400条），失败不影响爬取结果"""
    if not DEEPSEEK_API_KEY:
        return articles
    to_translate = [a for a in articles if not a.get("title_zh") and a.get("title")]
    if not to_translate:
        return articles
    # 最多翻译400条
    to_translate = to_translate[:400]
    idx = {a["title"]: a for a in to_translate}

    for start in range(0, len(to_translate), batch_size):
        batch = to_translate[start:start+batch_size]
        titles = [a["title"] for a in batch]
        prompt = ("将以下英文智库文章标题翻译成简洁中文，保留专有名词，"
                  "返回纯JSON数组，每项只含翻译后的中文字符串，顺序与输入一致，不要加序号或解释：\n"
                  + json.dumps(titles, ensure_ascii=False))
        payload = json.dumps({
            "model": "deepseek-chat",
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
            "max_tokens": 2000
        }, ensure_ascii=False)
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".json",
                                            delete=False, encoding="utf-8") as f:
                f.write(payload)
                tmp = f.name
            r = subprocess.run(
                ["curl","-sS","--max-time","30",
                 "-H","Content-Type: application/json",
                 "-H", f"Authorization: Bearer {DEEPSEEK_API_KEY}",
                 "-d", f"@{tmp}",
                 "https://api.deepseek.com/chat/completions"],
                capture_output=True, text=True, timeout=35)
            Path(tmp).unlink(missing_ok=True)
            if r.returncode != 0 or not r.stdout.strip():
                continue
            resp = json.loads(r.stdout)
            raw = resp["choices"][0]["message"]["content"].strip()
            # 去除 markdown 代码块
            raw = re.sub(r'^```[^\n]*\n?', '', raw).rstrip('`').strip()
            s = raw.find('['); e = raw.rfind(']')
            if s == -1 or e == -1: continue
            zh_list = json.loads(raw[s:e+1])
            for a, zh in zip(batch, zh_list):
                if zh and isinstance(zh, str):
                    a["title_zh"] = zh.strip()
            time.sleep(0.5)
        except Exception as ex:
            print(f"  [翻译异常:{ex}]")
            continue

    return articles


def crawl_sitemap(tank_name, cfg, existing_urls, limit):
    candidate = []
    xml = curl(cfg["url"], 10)
    if not xml: return []
    all_urls = sitemap_urls(xml)
    # 分子sitemap
    subs = [(u,d) for u,d in all_urls if 'sitemap' in u.lower()]
    direct = [(u,d) for u,d in all_urls if 'sitemap' not in u.lower()]

    if subs:
        filters = cfg.get("filter",[])
        if filters:
            subs = [(u,d) for u,d in subs if any(f.lower() in u.lower() for f in filters)]
        for sm,_ in subs[:30]:
            sub_xml = curl(sm, 8)
            sub_urls = sitemap_urls(sub_xml)
            candidate.extend(sub_urls)
            time.sleep(DELAY*0.3)
    else:
        candidate = direct

    pat = cfg.get("pat","")
    result = []
    seen = set()
    for url, date in candidate:
        if url in existing_urls or url in seen: continue
        if pat and not re.search(pat, url): continue
        if not is_recent(date): continue
        seen.add(url)
        result.append((url, date))

    result.sort(key=lambda x:x[1], reverse=True)
    result = result[:limit]

    arts = []
    for i,(url,sitemap_date) in enumerate(result):
        if i>0 and i%100==0: print(f"    sitemap进度 {i}/{len(result)}")
        html = curl(url, 8)
        title, desc, pub = extract_meta(html) if html else ("","","")
        if not title: title = url.rstrip("/").split("/")[-1].replace("-"," ").title()
        arts.append({"title":title,"title_zh":"","link":url,
                     "pubDate":pub or sitemap_date,"description":desc,"desc_zh":""})
        time.sleep(DELAY)
    return arts

# ── 爬取策略 B：RSS 全量 ──────────────────────────────────
def crawl_rss(rss_url, existing_urls, limit=200):
    xml = curl(rss_url, 10)
    items = parse_rss_items(xml, limit)
    return [a for a in items if a["link"] not in existing_urls]

# ── 爬取策略 C：Google News 年度搜索 ─────────────────────
def crawl_gnews(tank_name, domain, existing_urls, limit=100):
    arts = []
    # 按年度搜索
    for year in range(2016, datetime.now().year+1):
        query = f'site:{domain} after:{year}-01-01 before:{year+1}-01-01'
        url = f"https://news.google.com/rss/search?q={quote(query)}&hl=en-US&gl=US&ceid=US:en"
        xml = curl(url, 10)
        items = parse_rss_items(xml, 20)
        new = [a for a in items if a["link"] not in existing_urls]
        arts.extend(new)
        if len(arts) >= limit: break
        time.sleep(DELAY)
    # 再用机构名搜索
    if len(arts) < limit//2:
        query2 = f'"{tank_name}" report OR research OR policy'
        url2 = f"https://news.google.com/rss/search?q={quote(query2)}&hl=en-US&gl=US&ceid=US:en"
        xml2 = curl(url2, 10)
        items2 = parse_rss_items(xml2, 30)
        arts.extend([a for a in items2 if a["link"] not in existing_urls and a not in arts])
    return arts[:limit]

# ── 主流程 ────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tank", help="只爬指定智库（模糊匹配）")
    parser.add_argument("--limit", type=int, default=500,
                        help="每家目标篇数（batch模式=达标阈值；其他模式=单次上限）")
    parser.add_argument("--strategy", choices=["all","sitemap","rss","gnews","batch"],
                        default="all")
    parser.add_argument("--batches", type=int, default=2,
                        help="batch模式每次处理几家智库（默认2，约25分钟）")
    args = parser.parse_args()

    with open(TANKS_FILE,"r",encoding="utf-8") as f:
        all_tanks = json.load(f)

    archive  = load_archive()
    total_new = 0

    # ── batch 模式：自动挑选未达标 sitemap 智库，每轮处理若干家 ──
    if args.strategy == "batch":
        target  = args.limit   # 每家目标篇数
        per_run = args.batches # 本轮最多处理几家

        todo = []
        for tank in all_tanks:
            name  = tank.get("name","")
            if name not in SITEMAP_CONFIGS: continue
            entry = archive["tanks"].get(name, {})
            have  = len(entry.get("articles", []))
            done  = entry.get("done", False)
            if done or have >= target:
                if name not in archive["tanks"]:
                    archive["tanks"][name] = {"name": name, "articles": []}
                archive["tanks"][name]["done"] = True
                continue
            todo.append(tank)

        print(f"\n=== batch模式 | 目标{target}篇/家 | 待补{len(todo)}家 | 本轮{min(per_run,len(todo))}家 ===")
        if not todo:
            print("所有 sitemap 智库已达标！")
            save_archive(archive)
            return

        for tank in todo[:per_run]:
            name  = tank.get("name","")
            entry = archive["tanks"].get(name, {"name": name, "articles": []})
            existing_urls = {a["link"] for a in entry.get("articles",[])}
            need  = max(target - len(existing_urls), 0)
            print(f"\n[{name}] 已有{len(existing_urls)}篇，需新增{need}篇 → sitemap", end="", flush=True)
            new_arts = []
            try:
                new_arts = crawl_sitemap(name, SITEMAP_CONFIGS[name], existing_urls, need)
            except Exception as ex:
                print(f" [ERR:{ex}]", end="")

            if new_arts:
                new_arts = translate_archive_titles(new_arts)
                if name not in archive["tanks"]:
                    archive["tanks"][name] = {"name": name, "articles": []}
                old  = archive["tanks"][name]["articles"]
                seen = {a["link"] for a in old}
                added = [a for a in new_arts if a["link"] not in seen]
                archive["tanks"][name]["articles"] = added + old
                total_new += len(added)
                print(f" → +{len(added)}篇")
            else:
                print(" → 0篇（标记 done，下次跳过）")
                if name not in archive["tanks"]:
                    archive["tanks"][name] = {"name": name, "articles": []}
                archive["tanks"][name]["done"] = True

            have_now = len(archive["tanks"][name]["articles"])
            if have_now >= target:
                archive["tanks"][name]["done"] = True
                print(f"  ✓ {name} 已达标 {have_now}篇")
            save_archive(archive)  # 每家完成立即保存

        remaining = sum(
            1 for t in all_tanks
            if t.get("name","") in SITEMAP_CONFIGS
            and not archive["tanks"].get(t.get("name",""), {}).get("done", False)
            and len(archive["tanks"].get(t.get("name",""), {}).get("articles", [])) < target
        )
        print(f"\n本轮新增{total_new}篇，仍有{remaining}家未达标")
        return

    # ── 非 batch 模式（原有逻辑）──────────────────────────
    tank_count = 0

    for tank in all_tanks:
        name   = tank.get("name","")
        domain = tank.get("domain","")
        rss    = tank.get("rss","")

        if args.tank and args.tank.lower() not in name.lower():
            continue

        existing = archive["tanks"].get(name,{})
        existing_urls = {a["link"] for a in existing.get("articles",[])}
        print(f"\n[{name}] 已有{len(existing_urls)}篇", end="")

        new_arts = []

        # 策略A：有sitemap配置
        if name in SITEMAP_CONFIGS and args.strategy in ("all","sitemap"):
            print(" → sitemap", end="", flush=True)
            try:
                new_arts = crawl_sitemap(name, SITEMAP_CONFIGS[name], existing_urls, args.limit)
            except Exception as ex:
                print(f" [ERR:{ex}]", end="")

        # 策略B：有RSS且没走sitemap
        if not new_arts and rss and args.strategy in ("all","rss"):
            print(" → rss", end="", flush=True)
            try:
                new_arts = crawl_rss(rss, existing_urls, 200)
            except Exception as ex:
                print(f" [ERR:{ex}]", end="")

        # 策略C：Google News 补充
        if not new_arts and domain and args.strategy in ("all","gnews"):
            print(" → gnews", end="", flush=True)
            try:
                new_arts = crawl_gnews(name, domain, existing_urls, min(args.limit, 100))
            except Exception as ex:
                print(f" [ERR:{ex}]", end="")

        if new_arts:
            # 翻译新文章标题
            new_arts = translate_archive_titles(new_arts)
            if name not in archive["tanks"]:
                archive["tanks"][name] = {"name":name,"articles":[]}
            archive["tanks"][name]["articles"] = new_arts + archive["tanks"][name]["articles"]
            total_new += len(new_arts)
            print(f" → +{len(new_arts)}篇")
        else:
            print(" → 0篇")

        tank_count += 1
        # 每处理5家智库就存一次，防超时丢失
        if tank_count % 5 == 0 and total_new > 0:
            save_archive(archive)
            print(f"  [已存档，累计新增{total_new}篇]")

    save_archive(archive)
    print(f"\n完成！新增 {total_new} 篇，总计 {archive['total']} 篇")

if __name__ == "__main__":
    main()

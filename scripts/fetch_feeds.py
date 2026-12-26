#!/usr/bin/env python3
"""
美国科技智库情报平台 — 后端抓取脚本 v5
功能：
  1. 抓取250家智库文章
  2. 翻译标题+摘要（DeepSeek）
  3. 抓取政府政策动态（白宫/国会/联邦公报）
  4. AI归纳共同热点议题
  5. AI分析政策-智库关联
  6. AI生成每周情报简报
  7. AI按议题归类所有文章（议题追踪器数据）
  8. AI生成智库观点对比摘要
"""

import json, os, time, datetime, subprocess, urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote

SCRIPT_DIR = Path(__file__).parent
ROOT_DIR   = SCRIPT_DIR.parent
TANKS_FILE = SCRIPT_DIR / "think_tanks.json"
ALERTS_FILE= SCRIPT_DIR / "alerts_config.json"
OUT_FILE   = ROOT_DIR / "feeds.json"

PER_FEED   = 5
TIMEOUT    = 15
DELAY      = 0.3
BATCH      = 40

DEEPSEEK_KEY = os.environ.get("DEEPSEEK_API_KEY", "")
DS_URL = "https://api.deepseek.com/chat/completions"
UA = "Mozilla/5.0 (compatible; ThinkTankAggregator/1.0)"

POLICY_SOURCES = [
    {"name":"White House","name_zh":"白宫新闻","rss":"https://www.whitehouse.gov/feed/"},
    {"name":"Federal Register","name_zh":"联邦公报（行政令/规则）",
     "rss":"https://www.federalregister.gov/documents/search.rss?conditions%5Btype%5D%5B%5D=RULE&conditions%5Btype%5D%5B%5D=PRESDOCU"},
    {"name":"Congress.gov","name_zh":"国会最新立法动态",
     "rss":"https://www.congress.gov/rss/most-viewed-bills.xml"},
    {"name":"Senate Commerce Committee","name_zh":"参议院商业委员会",
     "rss":"https://www.commerce.senate.gov/rss/feeds/?type=press"},
    {"name":"House Science Committee","name_zh":"众议院科学委员会",
     "rss":"https://science.house.gov/rss.xml"},
]

# 预设追踪议题
TRACKED_TOPICS = [
    "AI regulation","semiconductor export control","AI safety",
    "China tech competition","autonomous weapons","data privacy",
    "quantum computing","biotech biosecurity","energy innovation",
    "disinformation","cyber security","AI governance"
]

def ds_call(prompt, max_tokens=2048, temperature=0.3):
    if not DEEPSEEK_KEY:
        return None
    payload = json.dumps({
        "model":"deepseek-chat",
        "messages":[{"role":"user","content":prompt}],
        "temperature":temperature,"max_tokens":max_tokens,
    }).encode("utf-8")
    req = urllib.request.Request(DS_URL, data=payload,
        headers={"Content-Type":"application/json",
                 "Authorization":f"Bearer {DEEPSEEK_KEY}"},method="POST")
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            return json.loads(r.read())["choices"][0]["message"]["content"].strip()
    except Exception as e:
        print(f"  [DS] {e}"); return None

def parse_json_from(raw):
    if not raw: return None
    for c in ('[', '{'):
        s=raw.find(c)
        if s==-1: continue
        e=raw.rfind(']' if c=='[' else '}')+1
        if e>0:
            try: return json.loads(raw[s:e])
            except: pass
    return None

# ── 翻译 ──────────────────────────────────────────────
def translate_batch(items):
    if not DEEPSEEK_KEY or not items:
        return [{"title_zh":"","desc_zh":""} for _ in items]
    lines=[]
    for i,it in enumerate(items):
        lines.append(f"[{i+1}T] {it['title']}")
        if it.get("desc"): lines.append(f"[{i+1}D] {it['desc'][:300]}")
    prompt=("将以下内容翻译成简洁中文。[nT]是标题（≤30字），[nD]是摘要（≤120字）。"
            "严格按原格式输出：\n\n"+"\n".join(lines))
    raw=ds_call(prompt,max_tokens=4096)
    if not raw: return [{"title_zh":"","desc_zh":""} for _ in items]
    result=[{"title_zh":"","desc_zh":""} for _ in items]
    for line in raw.splitlines():
        line=line.strip()
        if not line: continue
        for tag in ("T","D"):
            if line.startswith("[") and f"{tag}]" in line[:6]:
                be=line.find(f"{tag}]")
                try:
                    idx=int(line[1:be])-1
                    content=line[be+2:].strip()
                    if 0<=idx<len(result):
                        result[idx]["title_zh" if tag=="T" else "desc_zh"]=content
                except: pass
    return result

def translate_all(tanks):
    items,positions=[],[]
    for ti,tank in enumerate(tanks):
        for ai,art in enumerate(tank.get("articles",[])):
            items.append({"title":art.get("title",""),"desc":art.get("description","")})
            positions.append((ti,ai))
    if not items: return
    print(f"\n翻译 {len(items)} 条标题+摘要...")
    for start in range(0,len(items),BATCH):
        batch=items[start:start+BATCH]
        translated=translate_batch(batch)
        for (ti,ai),tr in zip(positions[start:start+BATCH],translated):
            tanks[ti]["articles"][ai]["title_zh"]=tr["title_zh"]
            tanks[ti]["articles"][ai]["desc_zh"]=tr["desc_zh"]
        print(f"  进度 {min(start+BATCH,len(items))}/{len(items)}")
        time.sleep(1.5)

# ── 议题追踪器 ────────────────────────────────────────
def build_topic_tracker(tanks):
    """把所有文章按预设议题归类"""
    if not DEEPSEEK_KEY: return {}
    # 收集所有文章标题
    all_articles=[]
    for tank in tanks:
        for art in tank.get("articles",[]):
            t=art.get("title_zh") or art.get("title","")
            if t:
                all_articles.append({
                    "tank":tank["name"],"tank_zh":tank.get("name_zh",""),
                    "title":t,"link":art.get("link",""),
                    "date":art.get("pubDate",""),
                    "desc":art.get("desc_zh") or art.get("description","")
                })
    if not all_articles: return {}

    sample=all_articles[:300]
    lines=[f"[{i+1}] [{a['tank']}] {a['title']}" for i,a in enumerate(sample)]
    prompt=(
        "以下是美国科技智库的文章标题，每条格式：[编号] [智库名] 标题。\n\n"
        +"\n".join(lines)
        +"\n\n请将每条文章归类到以下议题之一（取最相关的一个）：\n"
        +", ".join(TRACKED_TOPICS)
        +"\n\n输出JSON数组，每条格式：{\"idx\":1,\"topic\":\"AI regulation\"}\n"
        "不能归类的用topic:\"other\"。只输出JSON：\n"
    )
    raw=ds_call(prompt,max_tokens=3000)
    assignments=parse_json_from(raw) or []

    tracker={}
    for item in TRACKED_TOPICS+["other"]:
        tracker[item]=[]
    for a in assignments:
        idx=a.get("idx",0)-1
        topic=a.get("topic","other")
        if 0<=idx<len(sample) and topic in tracker:
            tracker[topic].append(sample[idx])

    # 过滤空议题
    return {k:v for k,v in tracker.items() if v}

# ── 共同议题分析 ───────────────────────────────────────
def analyze_hot_topics(tanks):
    # 收集文章及链接索引
    article_index = []
    titles=[]
    for tank in tanks:
        for art in tank.get("articles",[]):
            t=art.get("title_zh") or art.get("title","")
            if t:
                titles.append(f"[{tank['name']}] {t}")
                article_index.append({
                    "tank": tank["name"],
                    "tank_zh": tank.get("name_zh",""),
                    "title": t,
                    "link": art.get("link","")
                })
    if len(titles)<10: return []
    prompt=(
        "以下是美国250家科技智库本轮发布的文章标题：\n\n"
        +"\n".join(titles[:300])
        +"\n\n请分析并输出5-8个共同热点议题，每个议题包括："
        "议题名称（15字内）、主要观点摘要（80字内）、"
        "涉及的智库名单（逗号分隔，最多6个）、"
        "议题的政策含义（50字内）、"
        "最能代表该议题的3篇文章标题（从上面列表中选，原文）。"
        "严格按JSON数组格式输出：\n"
        '[{"topic":"...","summary":"...","tanks":["..."],"policy_implication":"...","rep_titles":["...","...","..."]}]'
    )
    raw=ds_call(prompt,max_tokens=2500)
    result = parse_json_from(raw) or []
    # 为每个代表文章匹配链接
    title_to_link = {a["title"]: a["link"] for a in article_index}
    for topic in result:
        rep_articles = []
        for rt in topic.get("rep_titles", []):
            link = title_to_link.get(rt, "")
            # 模糊匹配
            if not link:
                for a in article_index:
                    if rt[:20] in a["title"] or a["title"][:20] in rt:
                        link = a["link"]
                        break
            rep_articles.append({"title": rt, "link": link})
        topic["rep_articles"] = rep_articles
    return result

# ── 智库观点对比 ──────────────────────────────────────
def build_viewpoint_comparison(tanks):
    """选取影响力最高的10家智库，AI生成它们在核心议题上的观点对比"""
    top_tanks=[t for t in tanks if t.get("score",0)>=8.0][:10]
    if len(top_tanks)<3: return []
    summaries=[]
    for tank in top_tanks:
        arts=tank.get("articles",[])
        titles=[a.get("title_zh") or a.get("title","") for a in arts[:3]]
        if titles:
            summaries.append(f"【{tank['name']}】{' | '.join(titles)}")
    if not summaries: return []
    prompt=(
        "以下是美国顶级科技智库最新文章主题：\n\n"
        +"\n".join(summaries)
        +"\n\n请分析这些顶级智库在以下3个核心议题上的立场对比，"
        "找出共识与分歧：\n"
        "1. AI监管方式（严格监管vs行业自律）\n"
        "2. 对华科技政策（脱钩vs管控竞争）\n"
        "3. AI国防应用（激进部署vs审慎发展）\n\n"
        "严格按JSON数组输出，每个议题一条：\n"
        '[{"issue":"...","consensus":"...","divergence":"...","hawks":["..."],"doves":["..."]}]'
    )
    raw=ds_call(prompt,max_tokens=1500)
    return parse_json_from(raw) or []

# ── 政策-智库关联 ──────────────────────────────────────
def analyze_policy_link(policy_items,tanks):
    if not policy_items: return []
    policy_lines="\n".join(
        f"[P{i+1}] {p.get('title_zh') or p.get('title','')} —— {p.get('source_zh','')}"
        for i,p in enumerate(policy_items[:20])
    )
    tank_lines=[]
    for tank in tanks:
        for art in tank.get("articles",[]):
            t=art.get("title_zh") or art.get("title","")
            if t: tank_lines.append(f"[{tank['name']}] {t}")
    if not tank_lines: return []
    prompt=(
        "政府政策动态：\n\n"+policy_lines
        +"\n\n智库报告标题：\n\n"+"\n".join(tank_lines[:200])
        +"\n\n请找出政策与智库报告之间最有价值的5-8条关联，"
        "说明政策与报告的具体呼应点。"
        "严格按JSON数组输出：\n"
        '[{"policy_id":"P1","policy_title":"...","tank":"...","report_title":"...","link_note":"..."}]'
    )
    raw=ds_call(prompt,max_tokens=1500)
    return parse_json_from(raw) or []

# ── 每周情报简报 ───────────────────────────────────────
def generate_weekly_brief(tanks,policy_items,hot_topics,policy_links):
    """生成一份完整的每周中文情报简报"""
    today=datetime.date.today()
    # 只在周一生成（其他天直接跳过节省费用）
    # 如需每次都生成，注释掉下面两行
    # if today.weekday()!=0:
    #     return {"date":today.isoformat(),"content":"非周一，不生成简报","generated":False}

    art_count=sum(len(t.get("articles",[])) for t in tanks)
    tank_count=len([t for t in tanks if t.get("articles",[])])

    hot_text="\n".join(f"- {h['topic']}：{h['summary']}" for h in hot_topics[:5])
    policy_text="\n".join(
        f"- [{p.get('source_zh','')}] {p.get('title_zh') or p.get('title','')}"
        for p in policy_items[:8]
    )
    link_text="\n".join(
        f"- {l.get('policy_title','')} × {l.get('tank','')}：{l.get('link_note','')}"
        for l in policy_links[:5]
    )

    prompt=(
        f"请生成一份专业的美国科技智库情报周报（{today}）。\n\n"
        f"本轮数据：{tank_count}家智库有更新，共{art_count}篇文章\n\n"
        f"本轮热点议题：\n{hot_text}\n\n"
        f"政府政策动态：\n{policy_text}\n\n"
        f"政策-智库关联亮点：\n{link_text}\n\n"
        "请生成一份800-1000字的中文情报简报，包括：\n"
        "1. 本周核心动向（3-4条最重要的情报）\n"
        "2. 值得关注的议题趋势\n"
        "3. 政策-智库互动分析\n"
        "4. 对中国政策制定者的参考价值\n"
        "5. 下周值得关注的动向预判\n\n"
        "语言要专业、简洁，适合决策者阅读。"
    )
    content=ds_call(prompt,max_tokens=1500,temperature=0.5)
    return {
        "date":today.isoformat(),
        "week":today.isocalendar()[1],
        "content":content or "简报生成失败，请检查API配置。",
        "generated":bool(content),
        "stats":{"tanks":tank_count,"articles":art_count}
    }

# ── 关键词预警检测 ────────────────────────────────────
def check_alerts(tanks,policy_items):
    """读取 alerts_config.json 中的关键词，匹配本轮文章"""
    if not ALERTS_FILE.exists():
        # 创建默认配置
        default=[
            {"keyword":"China semiconductor","keyword_zh":"中国半导体"},
            {"keyword":"Taiwan","keyword_zh":"台湾"},
            {"keyword":"export control","keyword_zh":"出口管制"},
            {"keyword":"AI governance","keyword_zh":"AI治理"},
            {"keyword":"autonomous weapons","keyword_zh":"自主武器"},
            {"keyword":"NVIDIA chips","keyword_zh":"英伟达芯片"},
            {"keyword":"chip ban","keyword_zh":"芯片禁令"},
            {"keyword":"NDAA","keyword_zh":"国防授权法案"},
            {"keyword":"artificial intelligence regulation","keyword_zh":"AI监管立法"},
            {"keyword":"China military AI","keyword_zh":"中国军事AI"},
            {"keyword":"quantum computing","keyword_zh":"量子计算"},
            {"keyword":"biosecurity","keyword_zh":"生物安全"},
            {"keyword":"critical infrastructure","keyword_zh":"关键基础设施"},
            {"keyword":"disinformation","keyword_zh":"虚假信息"},
            {"keyword":"TikTok","keyword_zh":"TikTok"},
            {"keyword":"nuclear weapons","keyword_zh":"核武器"},
            {"keyword":"cyber attack","keyword_zh":"网络攻击"},
            {"keyword":"supply chain","keyword_zh":"供应链安全"},
            {"keyword":"OpenAI","keyword_zh":"OpenAI动态"},
            {"keyword":"Anthropic","keyword_zh":"Anthropic动态"},
        ]
        with open(ALERTS_FILE,"w",encoding="utf-8") as f:
            json.dump(default,f,ensure_ascii=False,indent=2)
        keywords=default
    else:
        with open(ALERTS_FILE) as f:
            keywords=json.load(f)

    alerts=[]
    for kw in keywords:
        kw_lower=kw["keyword"].lower()
        matches=[]
        for tank in tanks:
            for art in tank.get("articles",[]):
                title=(art.get("title","")+" "+art.get("description","")).lower()
                if kw_lower in title:
                    matches.append({
                        "tank":tank["name"],"tank_zh":tank.get("name_zh",""),
                        "title":art.get("title_zh") or art.get("title",""),
                        "link":art.get("link","")
                    })
        # 也检查政策
        for p in policy_items:
            if kw_lower in (p.get("title","")+" "+p.get("description","")).lower():
                matches.append({
                    "tank":p.get("source_zh","政府"),
                    "tank_zh":p.get("source_zh",""),
                    "title":p.get("title_zh") or p.get("title",""),
                    "link":p.get("link","")
                })
        if matches:
            alerts.append({
                "keyword":kw["keyword"],
                "keyword_zh":kw.get("keyword_zh",kw["keyword"]),
                "count":len(matches),
                "matches":matches[:10]
            })
    return alerts

# ── 抓取工具 ──────────────────────────────────────────
import re as _re

def strip_html(text):
    """剥离 HTML 标签，返回纯文本"""
    if not text: return ""
    # 先把常见 HTML 实体替换
    text = text.replace("&nbsp;"," ").replace("&amp;","&").replace("&lt;","<").replace("&gt;",">").replace("&quot;",'"')
    # 剥离所有标签
    text = _re.sub(r'<[^>]+>', '', text)
    # 清理多余空白
    text = _re.sub(r'\s+', ' ', text).strip()
    return text[:400]

def curl_get(url,timeout=TIMEOUT):
    try:
        r=subprocess.run(
            ["curl","-sL","--max-time",str(timeout),"--connect-timeout","8",
             "-H",f"User-Agent: {UA}",
             "-H","Accept: application/rss+xml,application/atom+xml,text/xml,*/*",url],
            capture_output=True,text=True,timeout=timeout+5)
        return r.stdout if r.returncode==0 and r.stdout.strip() else None
    except: return None

def parse_feed(xml_text,limit=PER_FEED):
    arts=[]
    if not xml_text: return arts
    xml_text=xml_text.lstrip("﻿")
    s=xml_text.find("<")
    if s>0: xml_text=xml_text[s:]
    try: root=ET.fromstring(xml_text)
    except: return arts
    chan=root.find("channel")
    if chan is not None:
        for item in chan.findall("item")[:limit]:
            def g(tag):
                el=item.find(tag)
                return (el.text or "").strip() if el is not None else ""
            title=g("title");link=g("link")
            if title and link:
                arts.append({"title":title,"title_zh":"","link":link,
                             "pubDate":g("pubDate"),"description":strip_html(g("description")),"desc_zh":""})
        return arts
    NS="http://www.w3.org/2005/Atom"
    for entry in (root.findall(f"{{{NS}}}entry") or root.findall("entry"))[:limit]:
        def ga(tag):
            el=entry.find(f"{{{NS}}}{tag}") or entry.find(tag)
            return (el.text or "").strip() if el is not None else ""
        title=ga("title")
        le=entry.find(f"{{{NS}}}link") or entry.find("link")
        link=(le.get("href","") or ga("link")) if le is not None else ""
        if title and link:
            arts.append({"title":title,"title_zh":"","link":link.strip(),
                         "pubDate":ga("updated"),"description":strip_html(ga("summary")),"desc_zh":""})
    return arts

def gnews(query,limit=PER_FEED):
    return parse_feed(curl_get(
        f"https://news.google.com/rss/search?q={quote(query)}&hl=en-US&gl=US&ceid=US:en"),limit)

# 过滤掉明显是网站导航页/介绍页的文章
JUNK_KEYWORDS = [
    "about us","about the","contact us","our team","careers","home -",
    "welcome to","site map","sitemap","subscribe","donate","newsletter",
    "cart -","bookstore","your first post","hello world",
    "网站地图","招聘","订阅","关于我们",
]
def is_junk(title):
    t = title.lower()
    return any(k in t for k in JUNK_KEYWORDS)

def fetch_one(tank):
    rss=tank.get("rss","");domain=tank.get("domain","");name=tank.get("name","")

    # 1. 官方 RSS（质量最高，直接用）
    if rss:
        arts=parse_feed(curl_get(rss))
        arts=[a for a in arts if not is_junk(a.get("title",""))]
        if arts: return arts,"rss"

    # 2. Google News 站内搜索，限定为报告/分析/研究类内容
    if domain:
        # 加 report OR analysis OR research 过滤掉导航页
        arts=gnews(f'site:{domain} (report OR analysis OR research OR policy)')
        arts=[a for a in arts if not is_junk(a.get("title",""))]
        if arts: return arts,"google-site"
        time.sleep(DELAY)

    # 3. 机构名+报告关键词
    if name:
        arts=gnews(f'"{name}" (report OR research OR policy)')
        arts=[a for a in arts if not is_junk(a.get("title",""))]
        if arts: return arts,"google-name"

    return [],"none"

def fetch_policy():
    items=[]
    for src in POLICY_SOURCES:
        arts=parse_feed(curl_get(src["rss"]),limit=8)
        for a in arts:
            a["source"]=src["name"];a["source_zh"]=src["name_zh"]
        items.extend(arts);time.sleep(DELAY)
    return items

# ── 主流程 ────────────────────────────────────────────
def main():
    # 时间预算：留10分钟给翻译+AI分析+提交，抓取最多占40分钟
    import time as _time
    START_TIME = _time.time()
    TIME_BUDGET_SECS = 40 * 60  # 40分钟给抓取

    with open(TANKS_FILE,"r",encoding="utf-8") as f:
        tanks=json.load(f)
    total=len(tanks);ok=0;result_tanks=[]

    print(f"=== 抓取 {total} 家智库 ===")
    for i,tank in enumerate(tanks,1):
        # 超时保护：剩余时间不足时停止抓取，提交已有数据
        elapsed = _time.time() - START_TIME
        if elapsed > TIME_BUDGET_SECS:
            print(f"\n⏱ 时间预算用尽（{elapsed/60:.1f}分钟），已抓{i-1}家，剩余{total-i+1}家留下轮。")
            # 把剩余智库以空文章填入，不影响输出结构
            for t in tanks[i-1:]:
                result_tanks.append({
                    "id":t.get("id"),"name":t.get("name",""),
                    "name_zh":t.get("name_zh",""),"category":t.get("category",""),
                    "category_zh":t.get("category_zh",""),"location":t.get("location",""),
                    "domain":t.get("domain",""),"source":"skipped",
                    "authority":t.get("authority",5),"gov_ties":t.get("gov_ties",5),
                    "score":t.get("score",5.0),"rank":t.get("rank",999),
                    "rank_note":t.get("rank_note",""),"articles":[],
                })
            break

        print(f"[{i:3}/{total}] {tank.get('name','')}",end=" ... ",flush=True)
        try: arts,source=fetch_one(tank)
        except Exception as e: arts,source=[],"error";print(f"ERR:{e}")
        else: print(f"{'OK' if arts else '--'} {len(arts)}条 ({source})",flush=True)
        if arts: ok+=1
        result_tanks.append({
            "id":tank.get("id"),"name":tank.get("name",""),
            "name_zh":tank.get("name_zh",""),"category":tank.get("category",""),
            "category_zh":tank.get("category_zh",""),"location":tank.get("location",""),
            "domain":tank.get("domain",""),"source":source,
            "authority":tank.get("authority",5),"gov_ties":tank.get("gov_ties",5),
            "score":tank.get("score",5.0),"rank":tank.get("rank",999),
            "rank_note":tank.get("rank_note",""),"articles":arts,
        })
        time.sleep(DELAY)

    print("\n=== 抓取政府政策 ===")
    policy_items=fetch_policy()
    print(f"  获取 {len(policy_items)} 条")

    print("\n=== 翻译 ===")
    translate_all(result_tanks)
    if policy_items and DEEPSEEK_KEY:
        p_trans=translate_batch([{"title":p["title"],"desc":p.get("description","")} for p in policy_items])
        for p,tr in zip(policy_items,p_trans):
            p["title_zh"]=tr["title_zh"];p["desc_zh"]=tr["desc_zh"]

    print("\n=== AI分析 ===")
    print("  → 共同热点议题...")
    hot_topics=analyze_hot_topics(result_tanks)
    print(f"     归纳 {len(hot_topics)} 个")

    print("  → 政策-智库关联...")
    policy_links=analyze_policy_link(policy_items,result_tanks)
    print(f"     找到 {len(policy_links)} 条")

    print("  → 议题追踪器...")
    topic_tracker=build_topic_tracker(result_tanks)
    print(f"     分类到 {len(topic_tracker)} 个议题")

    print("  → 智库观点对比...")
    viewpoint_compare=build_viewpoint_comparison(result_tanks)
    print(f"     生成 {len(viewpoint_compare)} 个议题对比")

    print("  → 每周情报简报...")
    weekly_brief=generate_weekly_brief(result_tanks,policy_items,hot_topics,policy_links)
    print(f"     简报生成{'成功' if weekly_brief.get('generated') else '跳过'}")

    print("  → 关键词预警...")
    alerts=check_alerts(result_tanks,policy_items)
    print(f"     触发 {len(alerts)} 个预警")

    output={
        "updated":datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total":total,"with_articles":ok,
        "tanks":result_tanks,
        "policy_items":policy_items,
        "hot_topics":hot_topics,
        "policy_links":policy_links,
        "topic_tracker":topic_tracker,
        "viewpoint_compare":viewpoint_compare,
        "weekly_brief":weekly_brief,
        "alerts":alerts,
    }
    with open(OUT_FILE,"w",encoding="utf-8") as f:
        json.dump(output,f,ensure_ascii=False,separators=(",",":"))
    print(f"\n完成：{ok}/{total}家有内容 | {len(policy_items)}条政策 | "
          f"{len(hot_topics)}议题 | {len(alerts)}预警")

if __name__=="__main__":
    main()

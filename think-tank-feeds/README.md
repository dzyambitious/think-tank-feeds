# 美国科技智库动态 · US Tech Think Tank Monitor

250 家美国科技智库，每小时自动抓取最新文章，前端零服务器部署于 GitHub Pages。

## 目录结构

```
├── index.html                   # 前端页面（优先读取 feeds.json）
├── feeds.json                   # 由 Actions 自动生成并提交
├── scripts/
│   ├── think_tanks.json         # 250 家智库名单（名称 / 域名 / RSS）
│   ├── fetch_feeds.py           # 抓取脚本：官方 RSS → Google News 兜底
│   └── requirements.txt        # 无需额外依赖，仅标准库 + curl
└── .github/workflows/
    └── update-feeds.yml         # 定时任务：每小时 :15 和 :45 触发
```

## 部署步骤（全程免费）

1. 新建一个 GitHub 仓库，把本目录所有文件按路径推送到 `main` 分支。

2. **Settings → Pages**：来源选 `Deploy from a branch`，分支选 `main`，目录选 `/（root）`，保存。

3. **Settings → Actions → General → Workflow permissions**：选 `Read and write permissions`，保存（让 Actions 能把 feeds.json 提交回仓库）。

4. **Actions 标签页 → Update feeds → Run workflow**：手动跑一次，生成首版 `feeds.json`。

5. 打开 Pages 网址（`https://<用户名>.github.io/<仓库名>/`）即可。

之后每小时 :15 / :45 自动刷新，页面会显示最新数据。

## 本地预览

```bash
cd think-tank-feeds
python -m http.server 8000
# 打开 http://localhost:8000
```

> 注意：必须用本地服务器，浏览器不允许 `file://` 协议下的 fetch 请求。

## 自定义

| 目的 | 操作 |
|------|------|
| 增删智库 | 编辑 `scripts/think_tanks.json` |
| 调整文章数 | 修改 `fetch_feeds.py` 中的 `PER_FEED`（默认 5）|
| 修改抓取频率 | 修改 `.github/workflows/update-feeds.yml` 中的 `cron`（最短 5 分钟）|
| 为智库补充 RSS | 在 `think_tanks.json` 对应条目填写 `rss` 字段 |

## 数据来源

- 官方 RSS（已收录约 40 家）：直接解析，速度快，内容准确
- Google News 站内搜索（`site:{domain}`）：覆盖绝大多数智库
- Google News 机构名搜索：兜底，适用于域名未知的机构

## 说明

本项目仅聚合标题与链接，不存储全文。所有文章版权归原智库所有。

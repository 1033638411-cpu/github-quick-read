# GitHub Quick Read · 每日开源热点速读 & 微信自动推送

基于 **GitHub Actions + GitHub Pages** 的零服务器成本开源项目速读工具：每天定时抓取你感兴趣的最新最热开源项目，自动过滤噪音与历史重复项，提炼 30 秒速读卡片并直接推送到**微信**，同时生成可检索、可回溯的静态网页日报。

---

## 核心特性

- **双源发现**：结合 **GitHub Search API**（按兴趣赛道关键词/语言/近期活跃度召回）与 **GitHub Trending**（每日飙升榜），不错过真正爆火的新项目。
- **双模式速读（AI 精读 + 规则降级）**：
  - 配置任意 OpenAI 兼容接口（DeepSeek / OpenAI / Kimi / 通义千问等）后，自动用中文提炼「一句话定位 / 核心亮点 / 适用场景 / 快速体验命令 / 入选理由」。
  - 未配置 API Key 或接口异常时，自动降级为纯本地 README 规则提取，**零费用也能稳定运行**。
- **冷却去重**：通过 `data/history.json` 记录已推送仓库，默认 14 天内不重复推送同一项目。
- **多渠道微信直达**：原生支持 **Server酱 Turbo**、**PushPlus**、**WxPusher**（推个人微信）及 **企业微信群机器人**（自动分段防止超长报错）。
- **静态网页归档**：自动更新 `docs/data/latest.json` 与 `docs/index.html`，配合 GitHub Pages 即可在手机/电脑浏览器随时筛选与翻看历史日报。
- **零外部依赖**：全部使用 Python 3.11+ 标准库编写，无需 `pip install`，GitHub Actions 秒级启动。

---

## 5 分钟零服务器部署（GitHub Actions + GitHub Pages）

### 1. 创建仓库并推送代码

将本目录全部文件推送到你自己的 GitHub 仓库（公开或私有均可；若使用免费版 GitHub Pages，建议设为公开仓库）。

### 2. 配置 GitHub Secrets 与 Variables

打开仓库 **Settings -> Secrets and variables -> Actions**：

1. 在 **Secrets** 中按需添加：
   - **微信推送（至少选一种）**：
     - Server酱 Turbo（推荐个人微信使用，[sct.ftqq.com](https://sct.ftqq.com/)）：添加 `SERVERCHAN_SENDKEY`
     - PushPlus（[pushplus.plus](https://www.pushplus.plus/)）：添加 `PUSHPLUS_TOKEN`
     - WxPusher（[wxpusher.zjiecode.com](https://wxpusher.zjiecode.com/)）：添加 `WXPUSHER_APP_TOKEN` 和 `WXPUSHER_UIDS`（多个 UID 用英文逗号分隔）
     - 企业微信群机器人：添加 `WECOM_WEBHOOK_URL`
   - **AI 精读（可选）**：
     - `LLM_API_KEY`：你的大模型 API Key（留空则自动使用规则提取模式）

2. 在 **Variables** 中按需添加（不配则使用默认值）：
   - `WECHAT_CHANNELS`：推送渠道，默认 `serverchan`（支持 `serverchan` / `pushplus` / `wxpusher` / `wecom`，多渠道用逗号分隔如 `serverchan,wecom`）
   - `LLM_BASE_URL`：默认 `https://api.deepseek.com/v1`
   - `LLM_MODEL`：默认 `deepseek-chat`
   - `PAGES_BASE_URL`：你的 GitHub Pages 地址（如 `https://<用户名>.github.io/<仓库名>/`），填写后微信消息顶部会自动附带跳转链接

### 3. 开启 GitHub Pages（静态速读卡片网页）

打开仓库 **Settings -> Pages**：
- **Source** 选择 `Deploy from a branch`
- **Branch** 选择 `main`（或你的默认分支），目录选择 `/docs`，点击 **Save**。

### 4. 手动触发验证

进入仓库 **Actions -> Daily GitHub Quick Read -> Run workflow**：
- 首次测试可将 `dry_run` 选为 `true`（只生成 `docs/` 静态页面，不推微信）。
- 确认无误后，`dry_run` 选 `false` 立即体验一次微信推送！之后每天北京时间 **08:30** 会自动执行。

---

## 本地运行与测试

需要 Python 3.10+：

```bash
# 1. 运行单元测试
python -m unittest discover -s tests -v

# 2. 复制环境变量并按需填写
cp .env.example .env

# 3. 本地干跑（生成 docs/ 下的数据与 Markdown，不推微信）
python -m src.main --dry-run

# 4. 纯规则模式测试（不调用 LLM）
python -m src.main --dry-run --no-ai
```

---

## 自定义兴趣赛道

编辑 [`config/interests.json`](config/interests.json) 即可随时增删改关注方向：
- `daily_limit`：每日精选上限（默认 `10`）
- `cooldown_days`：同一项目去重冷却天数（默认 `14`）
- `global_exclude_keywords`：全局屏蔽词（如 `awesome-`、`interview`、`cheatsheet` 等合集类项目）
- `tracks`：自定义赛道列表，可调整 `keywords`、`topics`、`languages`、`min_stars`、`quota` 与 `weight`

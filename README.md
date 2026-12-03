# Polymarket 数据分析平台

基于 Dash 的 Polymarket 预测市场数据分析平台，聚焦 Elon Musk 推文事件（7天 / 48小时系列）的价格-推文关联、市场命中模式与方向预测策略回测。

**公网地址**：https://13de11.pythonanywhere.com/

---

## 📂 目录结构

```
Polymarket_Analysis/
├── .github/workflows/            # GitHub Actions（线上数据每小时自动推送，每小时两个时间点兜底）
│   ├── musk-tweet-push.yml       #   推文：muskmeter → PA（每小时 :07 / :37 UTC）
│   └── price-push.yml            #   价格：Polymarket → PA（每小时 :23 / :53 UTC）
├── app_new.py                    # Dash 应用入口
├── config.py                     # 路径配置
├── requirements.txt
├── assets/
│   └── style.css                 # 全站样式 + CSS 设计系统
│
├── data/                         # 数据目录（不入 git）
│   ├── polymarket_data.db        # 原始全量库（本地分析用）
│   ├── elon_tweets_analysis.db   # 精简库（Web 用）
│   └── experiments/              # 实验配置（预留）
│
├── scripts/                      # 数据处理脚本
│   └── data_fetcher/
│       ├── create_tables.py
│       ├── sync_events.py        # 事件增量（series_id 驱动）
│       ├── sync_markets.py
│       ├── sync_prices.py
│       ├── import_tweets.py
│       ├── fetch_muskmeter.py   # muskmeter 推文爬虫（小时计数，固定 UTC-4；含整窗原子替换）
│       ├── backfill_history.py  # 历史批量回填（--replace 抓全校验 + 单事务删写；fill-only 保留）
│       ├── fetch_prices_ga.py   # GA 价格采集推送脚本（直连 CLOB → 聚合 → POST 回 PA）
│       ├── aggregate_prices_tweets.py  # 小时级聚合
│       ├── build_final_db.py     # 从原始库生成精简库
│       ├── check_db.py           # 数据库健康检查
│       └── run_all.py
│
├── src/dash_app/
│   ├── state/                    # 处理层全局状态
│   │   └── global_params.py
│   │
│   ├── ui/                       # UI 通用资源
│   │   └── theme.py              # 颜色常量（Plotly 图表用）
│   │
│   ├── pages/
│   │   ├── home.py
│   │   ├── price_tweet_analysis.py
│   │   ├── insights/
│   │   │   ├── layout.py         # Tab 内容内嵌 dcc.Tab children（T2）
│   │   │   ├── callbacks.py
│   │   │   ├── explorer.py       # IN-7 拆出纯计算函数
│   │   │   └── _blocks.py        # 通用 UI 块（info_block 等）
│   │   ├── shared/
│   │   │   └── params_panel.py   # 参数面板生成器
│   │   ├── backtest/
│   │   │   ├── layout.py
│   │   │   ├── callbacks.py
│   │   │   ├── params_panel.py
│   │   │   └── tabs/
│   │   │       ├── preview.py
│   │   │       ├── overview.py
│   │   │       ├── trades.py
│   │   │       └── evaluation.py
│   │   └── research/
│   │       ├── layout.py         # Tab 内容内嵌 dcc.Tab children（T2）
│   │       ├── filter_panel.py   # @callback 自动注册（T1）
│   │       └── tabs/
│   │           ├── comparison.py
│   │           ├── sensitivity.py
│   │           └── batch.py
│   │
│   └── utils/
│       ├── data_loader.py        # 数据读取（lru_cache）
│       ├── stats_loader.py
│       ├── parsing.py
│       ├── ui/
│       │   └── table.py          # 表格样式工具（td / th / table）
│       ├── research/
│       │   ├── params_schema.py  # 参数 + 指标元数据（单一数据源）
│       │   ├── strategy_config.py
│       │   ├── experiment.py
│       │   ├── storage.py
│       │   ├── serialize.py
│       │   └── batch.py
│       ├── signal/generator.py   # 方向信号生成器（核心策略逻辑）
│       ├── backtest/
│       │   ├── engine.py         # 回测引擎（模拟交易执行）
│       │   ├── runner.py         # 回测执行器（组装 prepare+generator+engine）
│       │   ├── prepare.py        # 数据准备（lru_cache）
│       │   └── baseline.py       # 基线策略（buy_and_hold）
│       ├── metrics/
│       │   ├── calculator.py     # 指标计算（独立函数）
│       │   ├── accuracy.py       # 多窗口方向准确率
│       │   └── hold_period.py
│       ├── comparison/engine.py  # 多策略对比引擎
│       └── analysis/sensitivity.py
│
└── archives/
```

---

## 📄 页面结构

| 路径 | 页面 | 功能 | Tab 机制 |
|------|------|------|----------|
| `/` | 首页 | 功能卡片 + KPI 数据概览（响应 series 切换） | — |
| `/analysis` | 价格-推文分析 | 事件内各市场价格与推文关系 | — |
| `/insights` | 数据分析中心 | 命中模式、推文热度图谱、推文探索器 | `dcc.Tab` children（T2） |
| `/backtest` | 预测回测 | 单事件信号评价 | 懒渲染（`render_tab_content` 回调按 active tab 生成） |
| `/research` | 策略研究 | 策略对比、敏感性、批量研究 | `dcc.Tab` children（T2） |

---

## 🚀 快速开始

```bash
pip install -r requirements.txt
python app_new.py
```

浏览器打开 `http://localhost:8050`。

> ⚠️ 本机 PATH 的默认 `python` 是 WorkBuddy 自带的，**没装 dash**。请用项目专用环境：
> ```bash
> D:/Miniconda/envs/Polymarket_Analysis/python.exe app_new.py
> ```
> 依赖（本机实测）：dash 4.4.1 / plotly 5.24.1 / pandas 3.0.3 / numpy 2.4.6 / openpyxl 3.1.5。

---

## 🤖 线上自动采集（2026-10-29 上线）

线上数据**每小时自动更新**，不再依赖手动上传精简库。本地流程仅用于大库维护和同步新事件。

### 架构

```
GitHub Actions（每小时两个错开的任务，各设双 cron 时间点兜底）：
  musk-tweet-push（:07 / :37 UTC）
    muskmeter.live 抓推文小时计数（WARP 代理过 Vercel 检查）
    → 解析（固定 UTC-4：网页小时 +4 = UTC）→ POST /collect/tweets → PA 写 tweet_hourly
  price-push（:23 / :53 UTC）
    GET /collect/tokens 拿活跃市场 token
    → 直连 Polymarket CLOB 拉最近 2 小时 1 分钟价
    → 聚合小时线 → POST /collect/prices-data → PA 写 price_hourly

PA 端点（秘钥鉴权，均支持 upsert，重复推送幂等）：
  GET  /collect/tokens        活跃市场 token 映射（只读）
  POST /collect/prices-data   接收价格行
  POST /collect/tweets        接收推文小时行
  GET  /collect/prices        PA 就地采集价格（手动/备用，走 PA 代理）
  GET  /collect/debug         Web 进程环境变量诊断
```

### 部署配置（一次性）

1. **WSGI 文件**（`/var/www/13de11_pythonanywhere_com_wsgi.py`，两行 env 都必须在
   `from app_new import ...` 之前）：
   ```python
   os.environ['COLLECT_KEY'] = '你的秘钥'
   os.environ['COLLECT_PROXY'] = 'http://proxy.server:3128'   # PA 免费版 Web 进程出网必须走内部代理
   ```
2. **GitHub 仓库** → Settings → Secrets → Actions → 添加 `COLLECT_KEY`（同一个秘钥）
3. `.github/workflows/` 两个 workflow 随仓库携带，push 后在 Actions 页启用

### 运维备忘

- **手动触发**：浏览器访问 `/collect/prices?key=秘钥`（加 `&limit_markets=5` 小样测试、
  `&backfill_hours=23` 补缺口——CLOB 单窗口 1 天上限）；`/collect/debug?key=秘钥` 看环境变量
- **GitHub 定时不可靠**：Actions 的 `schedule` 是"尽力而为"，实测可被延迟数小时甚至跳过
  （平台负载 / 仓库活跃度低）。对策已内置：①每个 workflow 每小时设两个 cron 时间点兜底
  ②推文每次全窗口 REPLACE 重推（≤8 天），天然自愈 ③价格采集器"缺口感知"——从各市场
  最后一条价格之后回看（最多 24 小时），不会因延迟产生断档
- **GitHub 60 天规则**：仓库 60 天无任何活动，定时 workflow 会被自动停用（有邮件提醒），
  到 Actions 页重新 enable 即可
- **新事件发现**：每周新事件上线后价格采集会提示"需本地周更同步"——跑一次本地
  `sync_events/sync_markets + build_final_db + 上传精简库` 即恢复
- **熔断保护**：`/collect/prices` 有 240 秒总熔断 + 逐市场提交，被掐不丢数据，
  返回里 `timed_out: true` 表示部分市场延到下一轮（每小时自动补齐）
- **采集排序**：市场按最近已知价格降序（"在打"的热门市场优先）

### 踩坑记录（架构为什么长这样）

- **muskmeter 在 Vercel 安全检查后面**：按 IP 段拦截数据中心流量——GA runner、无头浏览器
  （patchright + 指纹隐藏也不行）、公共中转服务全部实测被拦。解法：GA 上装 Cloudflare WARP
  代理模式（消费级 IP 信誉）通过；备用降级链：r.jina.ai 渲染中转 → patchright 浏览器
- **PA 免费版 Web 进程出网必须走内部代理**（Bash console 自动配了，Web 进程没有），
  不配置时连不上 Polymarket，表现为端点长时间无响应被掐
- **muskmeter 不同事件页对同一小时计数可能不一致**：只信事件自身窗口的数据，
  不采事件页的"上下文列"；爬虫默认抓滚动 7 天窗口（不带 eventId）
- **muskmeter 滚动首页有 14 天清零边界**（2026-11-23 实测）：滚动首页（`end≈now`）
  只保留最近约 14 天的真实值，更早的小时被网站清零——同一日期 11-08，滚动首页给
  8 条（0~20 点全 0）、显式 `start/end` 窗口给 30 条，边界精确落在"距今 14 天"。
  **显式指定 `start/end` 查历史不受此限**（实测 96 天前的数据与本地库逐格一致，
  比值 1.00）。因此 `fetch_muskmeter` 的时效截止（8 天）**只对滚动首页生效**，
  历史回填必须走 `--start/--end`（附带 `--max-age-days 0` 可手动取消截止）；
  线上 GA 推送仍只推最近 8 天。早期"一刀切全局截止"会把历史回填能力一起砍掉，
  导致本地库一断档就补不回来。
- **muskmeter 页面小时标签全年固定 UTC-4**（2026-12-03 确认，不随夏令时变）：
  爬虫解析和写库统一用 `timezone(timedelta(hours=-4))`，`PAGE_TZ` 不再用
  `America/New_York`。踩过的坑：用 IANA 时区时，11-01 冬令时后自动切 UTC-5，
  网页 `06:00` 被存成 UTC `11:00`（正确应为 `10:00`），库里 524 行整体晚 1 小时，
  已通过整窗回填修正。**任何新代码都不许再引入时区自动判断。**
- **推文统计右边界固定 UTC 16:00**（2026-12-03）：`stats_loader._event_tweet_stats`
  用 `end_dt.replace(hour=16)` 钉死，左闭右开，最后计入 UTC 15:00 那一格。
  Polymarket 的 `end_date` 11 月起按冬令时变 `17:00Z`，直接拿来当边界会多算 1 小时
  （15 个事件共多算 40 条推文）。
- **本地 CLOB 补价要走代理**：本机代理端口是 **HTTP 21081 / SOCKS 21080**
  （界面小字容易看成 21880/21881）。分钟价 `fidelity=1` 支持一次拉 **15 天**
  （约 9434 点/1 秒），现有 `sync_prices.py` 按 1 天切块太慢，批量补历史用 15 天分块。
- **sqlite3 把 numpy.int64 绑定成 BLOB**（条件永假、静默 0 行）：`run_query` 已统一
  coerce numpy 标量，新代码传参注意
- **`--force` 类"重建"必须显式全量**（2026-11-04 事故）：`aggregate_prices_tweets.py --force`
  原先会删表却只重建近 35 天事件，导致 6~9 月中旬的历史价格被清空（修复：force 时
  `all_history=True` 重建全部历史）。**教训**：任何"先删后建"的操作，覆盖范围必须写死且可见；
  上传精简库前必须核对数据时效（`build_final_db` 已加 >48 小时警告）

---

## 📊 数据处理流程

> ⚠️ 线上精简库已由「🤖 线上自动采集」每小时维护，以下本地流程仅用于
> **原始大库维护**和**新事件结构同步**（每周一次即可，见上方新事件发现备忘）。

```
1. 事件增量（series_id 驱动，自动刷新状态）
   python scripts/data_fetcher/sync_events.py

2. 市场增量（只拉近期/有变化的事件）
   python scripts/data_fetcher/sync_markets.py

3. 价格增量（price_sync_state 记账，已完结市场自动跳过）
   python scripts/data_fetcher/sync_prices.py

4. 导入推文（Excel → DB，增量；Excel 值修正后需 `--full` 重建，否则已存在的假 0 不会被更新）
   python scripts/data_fetcher/import_tweets.py --full
   # 或用爬虫保守回填（以 muskmeter 网页为准，只修 0/缺失，不覆盖非零值）：
   python scripts/data_fetcher/fetch_muskmeter.py --save --fill-only
   # 推荐：整窗原子替换（抓全 → 校验 32 天×24 小时 → 单事务删+写，失败整体回滚）：
   python scripts/data_fetcher/backfill_history.py --replace --start 2026-11-01 --end 2026-12-02 --apply

5. 聚合小时级数据
   python scripts/data_fetcher/aggregate_prices_tweets.py

6. 生成精简库（Web 用）
   python scripts/data_fetcher/build_final_db.py

7. 检查数据健康
   python scripts/data_fetcher/check_db.py
```

**一键全流程**：`python scripts/data_fetcher/run_all.py`

> 同步流程由 `price_sync_state` 表记账，重复运行安全：已完结的市场不再请求，
> 进行中的市场只拉上次探测点之后的增量。无需定期全量刷新。

---

## 🌐 部署流程

### 1. 代码更新

**本地**（代码 + 文档单笔提交，git add 用显式文件名）：
```bash
git add src/dash_app/pages/xxx.py README.md
git commit -m "..."
git push origin main
```

**PythonAnywhere Bash**：
```bash
cd /home/13de11/polymarket-analysis
git pull origin main
find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null
```

**Web 页面**：点 **Reload**。**浏览器**：`Ctrl + Shift + R`。

### 2. 数据库更新

1. 本地跑 `python scripts/data_fetcher/build_final_db.py`
2. 登录 PythonAnywhere → **Files** → `data/` 目录
3. **先删** `elon_tweets_analysis.db-wal` 和 `elon_tweets_analysis.db-shm`
4. 再上传 `elon_tweets_analysis.db`（覆盖）
5. Web 页面点 **Reload**

### 3. 缓存说明

`data_loader.py` 和 `backtest/prepare.py` 的高频函数带 `lru_cache`，cache key 含当日日期，**每天自动失效一次**。

- 数据更新后立刻生效：重启应用
- 不重启：第二天自动失效
- 手动清：`data_loader.clear_caches()` / `prepare.clear_prepare_cache()`

### 4. PythonAnywhere 常见坑

- **Web 标签 → Code 区**：
  - `Source code` 和 `Working directory` 都填 `/home/13de11/polymarket-analysis`
- **依赖升级后**：Web Reload + 浏览器 `Ctrl + Shift + R`
- **首次访问 `/research` 或 `/backtest`**：慢 1~2 秒（建 lru_cache），之后正常
- **空间配额（512MB）易满**：跑 `~/clean_pa.sh` 清理

---

## 🧠 策略逻辑简述

**方向判断**：
1. 估算总量 = 平均推文速率 × 剩余小时数
2. 距离 = |估算总量 − 市场中位数|
3. 容差过滤：距离 ≤ 容差 → 看平（→）
4. 噪音过滤：距离变动 ≤ 阈值 且 价格变动 ≤ 阈值 → 不触发新信号
5. 方向判断：距离变小 → ↑；变大 → ↓
6. 惯性保护：连续 ≥ N 小时无有效信号 → 强制看平
7. 动量修正：最近 6 小时速率变化调整估算总量（系数限制 0.8~1.2，递归累积）

**推文速率窗口**：
- `7d`：最近 168 小时滚动平均
- `gamestart`：从统计起点到当前累计平均
- `open`：从事件开盘到当前累计平均
- `自定义`：最近 N 小时滚动平均

**回测规则**：
- ↑ 信号 + 空仓 → 开仓（做多）
- ↓ 信号 + 持仓 → 平仓
- → 信号 → 不动
- 回测结束强制平仓
- 仅做多，无交易成本/滑点

**定位**：本工具的回测**不是策略优化器**，而是**信号处理效果的评价器**。

---

## 🔬 策略研究模块

### 核心能力

1. **策略对比**：3 张策略卡片，每张可覆盖任意参数（含窗口类型）
   - 资金曲线对比 + 绩效散点图 + 指标对比表
   - 导出指标表 / 交易明细 CSV
   - 一键带入信号回测（C1，当前失效，待修）
2. **敏感性分析**：3 种模式
   - 单参单市场 / 双参单市场网格 / **单参多市场集合**
   - 多市场模式下：Y 轴为平均指标，辅助线为正收益市场占比
3. **批量研究**：2 种模式
   - **多事件 × 目标市场** / **单事件 × 多子市场**
   - 聚合统计 + 标签 × 策略收益热力图 + 逐条明细 DataTable

### 扩展方式

- **加参数**：`PARAM_SCHEMA` 加一条 → 面板自动出现
- **加策略**：`STRATEGY_REGISTRY` 加一条 → 下拉自动出现 → 需在 `runner.py` 里按 `strategy_id` 分发

---

## 📈 回测模块

### 执行架构

```
点击「运行回测」
    ↓
save_params                    从组件读值 → global-params（带 _trigger）
    ↓
cache_backtest_result          监听 global-params；_trigger='run' 时才跑
    ↓
backtest-result-store          结果存 store
    ↓
render_tab_content             按 active tab 从 store 读，懒渲染（只渲染当前 tab）
```

### 4 个 Tab

| Tab | 内容 | 数据来源 |
|------|------|----------|
| 🔍 信号预览 | 价格 + 推文 + 信号点 / 估算总量 vs 实际累计推文 | 实时生成（params → generator） |
| 📊 绩效概览 | 资金曲线（含买卖点）+ 核心绩效 8 卡片 + 盈亏细节 5 卡片 | backtest-result-store |
| 📋 交易明细 | DataTable（排序 / 分页 / 导出）+ 外置筛选 | backtest-result-store |
| 📈 策略评估 | 多窗口准确率 + 策略 vs 基线 + 交易分布直方图 + 持仓周期分桶 | store + params |

### 参数面板

- 由 `pages/shared/params_panel.py` **schema 驱动生成**
- 分四步折叠：数据选择 / 观察维度 / 信号参数 / 评价假设
- 📖 **全部参数的大白话说明文档**：[`docs/回测参数说明.md`](docs/回测参数说明.md)（含定义/通俗解释/调参影响/指标解读）

---

## 🎨 UI 系统

### CSS 设计系统

`assets/style.css` 定义：

- **CSS 变量**：颜色、字号、间距、圆角、阴影
- **通用类**：`.card` / `.panel` / `.info-block` / `.kpi-card` / `.text-muted` / `.hint` 等

**用法**：
```python
html.Div("...", className="info-block")
html.Div([html.Div("总事件", className="kpi-label"),
          html.Div("42", className="kpi-value")], className="kpi-card")
```

**规则**：
- 固定样式 → `className`
- 动态样式（随数据变）→ `style`，值从 `ui/theme.py` 取

### Python 颜色常量

`ui/theme.py`：`COLOR_PRIMARY` / `COLOR_SUCCESS` / `COLOR_DANGER` 等。

**用于 Plotly 图表**（不能用 CSS）：
```python
from src.dash_app.ui.theme import COLOR_PRIMARY
line=dict(color=COLOR_PRIMARY)
```

### 表格工具

`utils/ui/table.py`：`td` / `th` / `table` 三件套，统一表头/内容居中。

---

## 🗺️ 整改路线图

> 2026-10-14 整体审计后重构。编号：C=跨页/闭环、F=金融逻辑、S=结构债、E=功能增强，前缀数字代表批次。

### 已完成 ✅

| 编号 | 内容 |
|------|------|
| P0 六项 | HM-3 / HM-2 / PT-4 / PT-1 / IN-9 / IN-8 |
| P1 前六项 | PT-2 X轴时间 / PT-5 图例位置 / IN-5 卡片统一 / HM-1 KPI响应series / IN-3 说明块抽组件 |
| IN-7 | `update_tweet_explorer` 拆出 `_resolve_range` + `_compute_stats` 纯函数 |
| T1 | 全仓回调统一 `@callback` 自动注册，删 `register_callbacks` 手动链 |
| T2 | insights/research Tab 改用 `dcc.Tab` children 机制，删 style-toggle 回调 |
| C1 | 跨页带参修复：两段式回调 + `refresh=True` 整页刷新 + `storage_type='session'` 持久化 |
| F1 | Sharpe 去年化：去掉 `sqrt(252*24)` 年化因子，返回周期内原始 mean/std |
| S4 | equity_curve Timestamp 序列化：经验证 Dash PlotlyJSONEncoder 已自动处理，非真实问题 |

### 第一批：核心闭环 + 高风险 ✅ 已完成

| 编号 | 问题 | 修法 | 结果 |
|------|------|------|------|
| C1 | 跨页带参失效 | 两段式回调 + refresh + session 存储 | 研究→回测闭环跑通 |
| F1 | Sharpe 年化虚高 | 去掉 `sqrt(252*24)` 年化因子 | Sharpe 从 5.29 → 0.068（周期内原始值） |
| S4 | equity_curve Timestamp 序列化风险 | 验证后确认非问题 | Dash 编码器自动转 ISO 字符串 |

### 第二批：一致性 + 指标补全 🟡

| 编号 | 问题 | 修法 |
|------|------|------|
| **S1** | metrics 两套实现：`BacktestEngine._calculate_metrics` vs `calculator.py`，Sharpe 口径不同 | 统一到 `calculator.py`，engine 只调它 ✅已统一 |
| **F3** | 方向准确率不看幅度：价格涨 0.001 跟涨 0.05 都算"正确" | 每窗口加对时均幅/错时均幅/每信号期望 ✅已完成（选幅度方案，弃加权） |
| **E3** | 策略对比曲线/散点重合时不可见 | 重合检测 + 黄色提示条 + 重合曲线虚线区分 ✅已完成 |
| **E1** | 缺 Sortino / Calmar / Exposure 指标 | ⏸️ 暂缓（2026-10-15 用户决定不做：calculator 已补算但 overview 白名单不展示，直接移除） |
| **F4** | explorer 三个"平均"口径不一致（旧 IN-13） | 统一活跃口径（平均/小时=活跃总数/活跃格数）+ Total行末格改日均 + 说明标注 ✅已完成 |
| **F2** | 无交易成本/滑点，回测收益偏乐观 | 概览卡片下加口径提示条 ✅已完成（选标注方案；不加费率参数——Polymarket 零手续费，硬编码费率会假精确） |

### 第三批：清理 + 功能扩展 🟢

| 编号 | 问题 | 修法 |
|------|------|------|
| **S2** | `insights-store` 死代码（旧 IN-1） | 删 ✅已完成（零读写的孤立 Store） |
| **S3** | `save_params` 新旧 ctx 风格混用 | 统一 `ctx.triggered_id` ✅已完成（复查全项目已是新风格，审计后重构中顺手解决） |
| **S5** | `backtest/callbacks.py` 残留 `import dash` | 换 `from dash import ctx` ✅已完成（复查无残留） |
| **S6** | 信号生成器状态是实例变量（旧 T3），`_determine_signal` 里 prev_distance 冗余更新 | 改局部变量或 dataclass ✅已完成（`_LoopState` dataclass；实例复用污染已修；改前后 4 组参数信号逐值一致） |
| **E4** | 只有 direction_signal 一种策略，buy_hold/reverse_signal 注释掉了（旧 T4+R4） | 注册表解注释 + runner 按 strategy_id 变换信号（buy_hold 全↑+**全部资金**一次买入 / reverse ↑↔↓ 互换），复用同一回测管线 ✅已完成（backtest 页基线三卡此前已有） |
| **B3** | research 参数面板未统一到 schema | 迁移 ✅已完成（复查：Phase C1-C3 重构后三 tab 配置区均由 PARAM_SCHEMA 驱动的 `create_shared_panel` 生成，无手写控件残留） |
| **F5** | 动量修正是递归累积，代码注释说"设计意图" | 实证确认实现**本就是非递归**（每行修正只依赖当行 avg_rate，逐行偏差 0）——系注释误导，已修正注释，行为零变化 ✅已完成 |
| **F6** | 命中阈值 0.99 硬编码（旧 IN-4 同类） | 参数化 ✅已完成（`stats_loader.HIT_THRESHOLD = 0.99` 单一来源，SQL 4 处 + 页面文案 5 处统一引用，行为零变化） |

### 2026-10-28 批次 ✅ 数据分析中心改造 + 命中口径统一 + muskmeter 爬虫

| 编号 | 内容 |
|------|------|
| E5 | `/insights` 总览 Tab 窗口化改造：新增 30/45/60/90 天数据窗口选择器（默认 30d）；KPI 重做为三组九卡（窗口规模 / 命中情况 / 最近事件），字段名带悬停解释；删除移动平均三卡（与推文分析 Tab 重复） |
| E6 | 新增「各区间命中次数」柱状图（窗口内，0-39 显示为 ＜40）；热力图样式优化（格子间隙 + 命中/未命中悬停文案） |
| F7 | 命中判定统一为**结算价口径**（结算时刻 end_date 及之前最后一条价格 > 阈值），`stats_loader._LATEST_PRICE_SUBQUERY` 单一来源，总览/热力图/Tab3 直方图三处统一；修复最热区间 `COUNT(*)` 误数小时行的老 bug |
| F8 | 数据完整性过滤：价格数据未同步到结算时刻的事件不参与数据分析中心统计（避免已结束事件与命中数不一致）；`get_overview_stats` 增加 `window_days` 参数（None=全系列，首页兼容） |
| T8 | 新增 muskmeter 推文爬虫 `fetch_muskmeter.py`：SSR 页面直接解析（requests 可过 Vercel 检查），时区用 America/New_York（自动夏令时；**后于 2026-12-03 改为固定 UTC-4，见 D1**），支持 `--save --fill-only` 保守回填（只修 0/缺失）与 `--check` 对比 |

**口径备注**：muskmeter 不同事件页对同一小时计数可能不一致（当前事件页的上下文列对事件开始日之前的天会丢数据）——爬虫只采事件自身窗口；时区已于 2026-12-03 改为全年固定 UTC-4，不再随夏令时变。

### 2026-10-29 批次 ✅ 线上自动化部署 + 推文链路攻坚 + 48h 推文图 bug 修复

| 编号 | 内容 |
|------|------|
| T8 续 | muskmeter 抓取穿透 Vercel 安全检查四轮攻坚（requests → playwright → patchright → **WARP 代理模式成功**），降级链定型：WARP 直连 → jina 渲染中转 → patchright 浏览器兜底 |
| A1 | 线上自动采集上线（架构见 🤖 章节）：GA 双 workflow + PA 五个 /collect 端点 + market_tokens 随库携带 |
| A2 | 缓存 key 按天 → 按小时（data_loader/prepare/stats_loader），配合每小时采集 |
| F9 | 48h 事件推文图不显示修复：sqlite3 将 numpy.int64 绑定成 BLOB（条件永假静默 0 行），run_query 统一 coerce numpy 标量 |
| F10 | game_start_time 缺失回填：同步早于比赛窗口开始时 API 返回 null 且不回填（影响全部活跃事件），build_final_db 增加 slug 起始日 16:00 UTC 推导兜底（5/5 已知值验证一致），sync_markets upsert 改 COALESCE 防 null 覆盖 |
| A3 | 采集健壮性：/collect/prices 240 秒总熔断 + 逐市场提交（PA 单 worker 防僵尸任务拖死）+ 市场按价格活跃度排序（在打市场优先）+ no_data/fetch_errors 计数分离 + /collect/debug 诊断端点 |

### 保留项（旧 P2/P3 未重新编号）

### 2026-12-03 批次 ✅ 老平台数据回填 + 时区修复 + 推文页命中口径

| 编号 | 内容 |
|------|------|
| D1 | 推文时区从 `America/New_York` 改**固定 UTC-4**（网页小时+4=UTC），清除 524 行冬令时错位数据 |
| D2 | 推文整窗原子回填：`backfill_history.py --replace` 抓全校验（32天×24h）后单事务删+写，失败整体回滚；默认分段 10 天 |
| D3 | 价格回填：经本地 HTTP 代理 21081 补 14 个新事件 / 260 市场 / 236 token 分钟价（15 天分块），重跑聚合 + 重建精简库 |
| D4 | 推文页 `/analysis` 命中区间改为**按推文总数落在档位**判定（`get_tweet_hit_market`），不再用价格反推；回测/Insights/Research 保持价格口径不变 |
| D5 | 推文统计右边界固定 UTC 16:00（最后计入 15:00），消除冬令时多算 1 小时；修正 10-06 单格错误数据（推文总数 330→327，与 muskmeter EVENT TOTAL 对上） |

**数据现状**：精简库 135 事件 / 2270 市场 / 389,766 价格小时 / 7,824 推文；价格到 12-03 04:00 UTC，推文到 12-03 03:00 UTC；最近 10 个已结束事件回测 10/10 通过。

| 旧编号 | 问题 |
|--------|------|
| PT-6 | `price_tweet_analysis` 加"导出当前数据"按钮 |
| PT-3 | `update_chart` 重复调用 `get_markets_by_event` |
| PT-7 | "±2" 硬编码，改为控件 |
| IN-6 | insights 回调没 `prevent_initial_call` |
| IN-10 | 冗余 `if not df.empty` 检查 |
| IN-11 | `go.Table` 高度硬算 |
| IN-12 | explorer 3 个回调分散 |
| HM-4 | 首页 KPI 在 layout 阶段查库 |
| T7 | 研究面板懒加载 |
| T5b | 敏感性/网格分析提速 |
| R6 / R7 | 服务器端存储 / 多用户（远期） |
| E2 / E3-old / E4-old | 参数寻优 / 实时数据 / 信号导出（远期） |

---

## ⚠️ 已知问题

| 问题 | 影响 | 状态 |
|------|------|------|
| `research-params-store` State 跨页告警 | 在 /backtest 页时 console 出现 nonexistent object 警告 | 无害（suppress_callback_exceptions 未完全吞 State 校验），不影响功能 |
| Sharpe 为周期内值非年化值 | 数字偏小（如 0.07），不能与传统年化 Sharpe（1~3）直接比 | 设计如此：7 天数据不该年化，衡量的是回测期内每小时信噪比 |
| muskmeter 事件页数据不一致 | 当前事件页的上下文列（事件开始日之前的天）可能缺数；旧事件页带错误 eventId 会超时 | 已规避：爬虫只采事件自身窗口；历史回填用各事件自己的 start/end（无需 eventId） |
| 单格推文数据与网页不符 | 极个别历史格（如 10-06 22:00 曾存 3，网页实为 0），成因不明、属个例 | 已核对修正；如再发现用 `--replace` 整窗原子替换对应窗口即可，不扩大范围 |
| import_tweets 增量模式不修正旧值 | `INSERT OR IGNORE` 跳过已存在行，Excel 修正的假 0 不会生效 | 已文档化：Excel 值修正后必须 `--full` 重建，或改用爬虫 fill-only 回填 |

---

## 📝 说明

- `data/*.db` 不入 git
- `archives/` 不参与 Web
- 部署用精简库 `elon_tweets_analysis.db`（约 34.7 MB，线上由自动采集维护）
- `_test_*.py` / `_find_*.py` / `_diag*.py` / `_diag_*.html` 为本地调试文件，不入 git

---

## 📌 版本状态

- **稳定可用**：观察层（`/`、`/analysis`、`/insights`）、回测模块、策略研究三 Tab、跨页带参闭环（C1 已修）
- **审计整改**：**全部完成**——第一批（C1/F1/S4）、第二批（S1/F3/E3/E1/F4/F2，E1 暂缓）、第三批（S2/S3/S5/S6/E4/B3/F5/F6）✅（详见整改路线图）
- **2026-10-28 批次**：✅ 总览窗口化改造（E5/E6）+ 命中结算价口径统一（F7）+ 数据完整性过滤（F8）+ muskmeter 爬虫（T8）
- **2026-10-29 批次**：✅ 线上自动采集上线（推文/价格双 GitHub Actions 每小时推送）+ 48h 推文图 bug 修复（numpy BLOB 绑定 + game_start_time 回填）+ 缓存按小时失效
- **2026-12-03 批次**：✅ 时区固定 UTC-4 + 推文/价格历史回填 + 推文页命中口径改推文总数 + 统计右边界固定（详见整改路线图）

---

## 🛠️ 运维备忘

- **PythonAnywhere 空间清理**：`bash ~/clean_pa.sh`
- **依赖版本**：
  - Python：本地 3.13 / PA 3.11（差异容忍）
  - dash：4.4.1（两端一致）
  - plotly：本地 5.24.1 / PA 6.8.0（差异容忍）
  - pandas：本地 3.0.3 / PA 2.2.2（差异容忍）
  - numpy：本地 2.4.6 / PA 2.1.0（差异容忍）
- **`requirements.txt`**：只钉 dash / plotly / openpyxl；pandas / numpy 给范围

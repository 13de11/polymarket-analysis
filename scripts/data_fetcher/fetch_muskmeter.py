#!/usr/bin/env python3
"""
muskmeter.live 爬虫（原型阶段：抓取 + 解析 + 打印/校验，不写数据库）

数据源：https://www.muskmeter.live/?start=<unix>&end=<unix>&eventId=<id>&eventType=weekly
页面为 Svelte SSR，小时 × 日期矩阵直接在 HTML 里：
- 表头：day-name/day-number（只有"周几 + 日号"，月份由 end 参数倒推）
- 每行：hour-label（HH:MM）+ N 个日期单元格 + 行尾 AVG（浮点，丢弃）
- 另有 Total / Trend 两种特殊行（跳过）
- 未来日期的格子显示 0（过滤，不入库）

时区：muskmeter 网页的小时标签全年固定 UTC-4，不随美国夏令时变化。
因此换算写死 timezone(timedelta(hours=-4))：网页小时 + 4 = UTC。
⚠️ 不要用 America/New_York：11 月夏令时结束后它会自动切 UTC-5，
   网页 06:00 会被存成 UTC 11:00（正确是 UTC 10:00），其后全部错位 1 小时。

用法：
  python scripts/data_fetcher/fetch_muskmeter.py                          # 抓默认 URL（滚动窗口），打印矩阵（不写库）
  python scripts/data_fetcher/fetch_muskmeter.py --save --fill-only       # 同上，并把差异保守回填本地库
  python scripts/data_fetcher/fetch_muskmeter.py --start <unix> --end <unix>   # 指定历史窗口（回填用）
  python scripts/data_fetcher/fetch_muskmeter.py --max-age-days 0         # 手动取消时效截止
  python scripts/data_fetcher/fetch_muskmeter.py --html _diag_musk_page.html   # 离线解析已保存的页面
  python scripts/data_fetcher/fetch_muskmeter.py --check                  # 仅对比汇总，不列明细

时效截止（MAX_PUSH_AGE_SECONDS）只对"滚动首页"生效：
  - 滚动首页（end≈now）只保留最近约 14 天的真实值，更早的小时被网站清零，
    所以默认丢弃 8 天以前的小时；
  - 显式指定 --start（或 --url 且 end 在过去）时网站不清零（实测 96 天前的数据
    与本地库逐格一致），因此**不做截止**，让历史回填能拿到全部数据；
  - --push 推线上时始终只推最近 8 天（线上每小时跑，推全窗口没有意义）。
"""

import sys
import os
import re
import time
import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

# 项目根目录加入 sys.path（对比模式查库用）
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_BASE = "https://www.muskmeter.live/"

# 滚动首页（end≈now）只保留最近约 14 天的真实值，更早的小时会被网站清零显示。
# 实测边界：同一日期 11-08，滚动首页给 8 条（0~20 点全 0），显式 start/end 窗口
# 给 30 条——清零范围精确落在"距今 14 天之前"。
#
# 因此时效截止的正确作用域是：
#   1. 默认滚动窗口（未指定 start）：只保留 8 天内，覆盖所有活跃事件窗口（7d）+ 余量；
#   2. 显式历史窗口（--start，或 --url 且 end 在过去）：网站**不清零**（实测 96 天前
#      的数据与本地库逐格一致，比值 1.00），全量保留——历史回填靠这条路径；
#   3. --push 推线上：始终只推最近 8 天（见 main）。
# 早期实现是"一刀切全局截止"，把第 2 条路径也砍了，导致本地库一断档就补不回来。
MAX_PUSH_AGE_SECONDS = 8 * 86400

def _default_url() -> str:
    """默认抓"最近 7 天 → 现在"的窗口（不带 eventId，muskmeter 支持任意时间窗口，
    已实测）。自动化场景下窗口随时间自动滑动，永不失效。"""
    now = int(time.time())
    return (f"{DEFAULT_BASE}?start={now - 7 * 86400}&end={now}"
            "&eventType=weekly&source=3")

# 页面矩阵小时标签全年固定 UTC-4（已在另一平台验证），不随夏令时变化。
# 换算规则：网页小时 + 4 = UTC。禁止改用 America/New_York。
PAGE_TZ = timezone(timedelta(hours=-4))

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/126.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def fetch_html(url):
    """抓取页面。降级链：SOCKS 代理直连 → r.jina.ai 渲染 → 真实浏览器。

    背景：muskmeter 在 Vercel 安全检查后面，会对数据中心 IP（GitHub Actions、
    各种代理服务的出口）弹挑战页。换请求头没用（IP 信誉问题），实测：
    - requests 直连（数据中心 IP）→ 429
    - patchright 无头浏览器 → 挑战页无限转圈
    - allorigins/codetabs 等公共中转的出口 IP → 同样被拒
    因此 GA 环境用 Cloudflare WARP 代理模式（消费级 IP 信誉）+ jina 渲染中转。
    """
    proxies = None
    socks = os.environ.get("SOCKS_PROXY", "")
    if socks:
        proxies = {"http": socks, "https": socks}
        print(f"  🧦 使用 SOCKS 代理: {socks}")

    resp = requests.get(url, headers=HEADERS, timeout=30, proxies=proxies)
    if resp.status_code == 429 or "Security Checkpoint" in resp.text:
        print("  ⚠️ 直连被 Vercel 安全检查拦截，尝试 r.jina.ai 渲染中转…")
        html = fetch_html_jina(url)
        if html:
            return html
        print("  ⚠️ jina 中转未取到有效页面，尝试真实浏览器抓取…")
        try:
            return fetch_html_browser(url)
        except ImportError:
            raise RuntimeError(
                "直连被拦、jina 无效，且未安装 playwright 无法使用浏览器抓取")
        except Exception as e:
            raise RuntimeError(f"直连被拦、jina 无效，浏览器抓取也失败: {e}")
    resp.raise_for_status()
    return resp.text


def fetch_html_jina(url):
    """r.jina.ai 渲染中转：jina 用自己的渲染基础设施抓页面。

    x-respond-with: html 返回挑战通过后的完整 HTML，可直接复用现有解析器；
    取不到有效页面时返回 None，并打印响应样本供诊断。
    """
    try:
        resp = requests.get(
            f"https://r.jina.ai/{url}",
            headers={"x-respond-with": "html", "User-Agent": HEADERS["User-Agent"]},
            timeout=120)
    except Exception as e:
        print(f"  [jina] 请求失败: {type(e).__name__}: {str(e)[:120]}")
        return None
    if resp.status_code != 200:
        print(f"  [jina] HTTP {resp.status_code}")
        return None
    text = resp.text
    if "Security Checkpoint" in text or "heatmap" not in text:
        print(f"  [jina] 响应无效（{len(text):,} 字符），样本: {text[:200]}")
        return None
    print(f"  [jina] 成功取得渲染页面，{len(text):,} 字符")
    return text


def fetch_html_browser(url):
    """真实浏览器抓取：自动执行 Vercel 挑战 JS 并通过

    浏览器驱动优先级：patchright（playwright 反检测补丁版）> playwright。
    启动参数做了无头自动化指纹隐藏（webdriver/chrome 对象等）。
    失败时输出诊断信息（页面标题 + 内容片段），便于判断卡在哪。
    """
    try:
        from patchright.sync_api import sync_playwright as sync_pw
        driver_name = 'patchright'
    except ImportError:
        from playwright.sync_api import sync_playwright as sync_pw
        driver_name = 'playwright'

    with sync_pw() as p:
        browser = None
        # 优先用系统安装的 Google Chrome（品牌通道，指纹比 chromium 更真实）
        for launch_kwargs in ({'channel': 'chrome', 'headless': True},
                              {'headless': True}):
            try:
                browser = p.chromium.launch(**launch_kwargs)
                break
            except Exception:
                continue
        if browser is None:
            raise RuntimeError('无法启动浏览器（chrome 通道和内置 chromium 都失败）')

        try:
            page = browser.new_page(user_agent=HEADERS['User-Agent'], locale='en-US')
            # 隐藏无头自动化的常见检测点
            page.add_init_script("""
                Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                window.chrome = window.chrome || { runtime: {} };
                Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
                Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
            """)
            page.goto(url, wait_until='domcontentloaded', timeout=60000)

            # 检查点页会自动执行挑战 JS 后放行；循环等待真实热力图出现（最多 90 秒）
            deadline = time.time() + 90
            while time.time() < deadline:
                html = page.content()
                if 'Security Checkpoint' not in html and 'heatmap' in html:
                    return html
                page.wait_for_timeout(2000)

            # 诊断信息：看到底卡在什么页面
            html = page.content()
            snippet = re.sub(r'\s+', ' ', html)[:300]
            raise RuntimeError(
                f'等待 90 秒仍未通过安全检查 [driver={driver_name}] '
                f'页面标题="{page.title()}" 内容片段="{snippet}"')
        finally:
            browser.close()


def parse_heatmap(html: str, end_ts: int):
    """解析小时 × 日期矩阵

    页面上可能有多个 meter 的热力图（mojometers 系列组件），按 heatmap 分块，
    取含完整小时行（≥20 行）的推文主表。

    返回 (title, records):
      title: 页面事件标题，如 'Elon Musk # tweets October 23 - October 30, 2026?'
      records: [{date_et: 'YYYY-MM-DD', hour: 0..23, count: int|None, ts_utc: int, future: bool}]
    """
    tz = PAGE_TZ

    day_header_re = (r'day-name svelte-[\w-]+">([A-Za-z]{3})</div>\s*'
                     r'<div class="day-number svelte-[\w-]+">(\d+)<')

    # ---- 按 heatmap 分块，选小时行最全的块（推文主表） ----
    best_block = None
    for block in html.split('<div class="heatmap')[1:]:
        heads = re.findall(day_header_re, block)
        hour_rows = len(re.findall(r'hour-label svelte-[\w-]+">\d{2}:\d{2}<', block))
        if heads and hour_rows >= 20 and (best_block is None or hour_rows > best_block[1]):
            best_block = (heads, hour_rows, block)
    if best_block is None:
        raise RuntimeError("未找到推文热力图，页面结构可能已变化")
    heads, hour_rows_found, block = best_block
    n_days = len(heads)

    # 末列锚点推断：实测规则是 end 参数的 UTC 日期（滚动窗口 end=now 时页面会
    # 包含"今天"整列），但跨 UTC 零点时列布局会有过渡态、且网站首列偶有渲染 bug，
    # 因此取"日号匹配数最多"的锚点，允许个别列不符（最旧的边缘列本来就会被
    # MAX_PUSH_AGE_SECONDS 丢弃，不影响数据）
    end_utc = datetime.fromtimestamp(end_ts, tz=timezone.utc).date()
    end_et = datetime.fromtimestamp(end_ts, tz=tz).date()
    today_et = datetime.now(tz).date()
    candidates = []
    for cand in (end_utc, end_et, today_et):
        if cand not in candidates:
            candidates.append(cand)

    best = None  # (匹配数, 锚点, 日期列表)
    for anchor in candidates:
        cand_days = [anchor - timedelta(days=n_days - 1 - k) for k in range(n_days)]
        matches = sum(1 for (_, num), d in zip(heads, cand_days) if d.day == int(num))
        if best is None or matches > best[0]:
            best = (matches, anchor, cand_days)

    matches, anchor, days = best
    if matches < n_days - 1:
        raise RuntimeError(
            f"日期倒推校验失败：最优锚点 {anchor} 仅匹配 {matches}/{n_days} 列，"
            "页面列布局可能已变化，需要调整推断逻辑")
    if matches < n_days:
        print(f"⚠️ 表头有 {n_days - matches} 列日号与推算不符（网站边缘渲染 bug），"
              f"按最优锚点 {anchor} 继续（边缘列数据会被时效截止丢弃）")

    # 星期仅警告不报错（实测网站对窗口首列的星期标注偶有 bug）
    weekday_map = {'Mon': 0, 'Tue': 1, 'Wed': 2, 'Thu': 3, 'Fri': 4, 'Sat': 5, 'Sun': 6}
    for (name, _), d in zip(heads, days):
        if weekday_map.get(name) != d.weekday():
            print(f"⚠️ 星期标注与推算不符（表头 {name} {d.day} 号，实际 {d}），按日号倒推继续")
            break

    # ---- 页面事件标题 ----
    m = re.search(r'>([^<]*[Tt]weets[^<]{0,60})<', html)
    title = m.group(1).strip() if m else "(未找到事件标题)"

    # ---- 小时行（仅限主表块内，避免混入其他 meter 的数据） ----
    # 按 hour-label 切分；只保留 HH:MM 形式（排除 Total/Trend/空表头）
    parts = re.split(r'hour-label svelte-[\w-]+">', block)
    now_utc = time.time()

    records = []
    for seg in parts[1:]:
        hm = re.match(r'(\d{2}):(\d{2})<', seg)
        if not hm:
            continue
        hour = int(hm.group(1))

        cells = re.findall(r'<div class="cell[^"]*"[^>]*>([^<]*)</div>', seg)
        # 末尾是 AVG 浮点列，丢掉；不足的补 None
        if len(cells) > n_days and '.' in cells[-1]:
            cells = cells[:n_days]
        cells = (cells + [None] * n_days)[:n_days]

        for day_date, raw in zip(days, cells):
            raw = (raw or '').strip()
            if raw in ('', '—'):
                count = None
            elif raw.isdigit():
                count = int(raw)
            else:
                count = None

            # 页面小时 → UTC 时间戳：全年固定 UTC-4，网页小时 + 4 = UTC
            dt_et = datetime(day_date.year, day_date.month, day_date.day,
                             hour, 0, tzinfo=tz)
            ts_utc = int(dt_et.timestamp())
            records.append({
                'date_et': day_date.isoformat(),
                'hour': hour,
                'count': count,
                'ts_utc': ts_utc,
                'future': ts_utc > now_utc,
            })

    return title, records


def print_matrix(records, n_days=15):
    """按 天×小时 矩阵打印（future 标 *，缺格显示 —）

    注意：records 可能不含某天的全部 24 小时——8 天时效截止会把窗口最旧那天
    切掉一半（例如 11-14 只留下 21/22/23 点）。因此按 (日期, 小时) 建字典查，
    缺格打印 —，不能用 next() 假定每格都有记录。
    """
    by_date = {}
    for r in records:
        by_date.setdefault(r['date_et'], {})[r['hour']] = r
    dates = sorted(by_date)
    print(f"{'hour':>6} | " + " ".join(f"{d[5:]:>4}" for d in dates))
    for hour in range(24):
        row = []
        for d in dates:
            r = by_date[d].get(hour)
            if r is None:  # 该小时已被 8 天时效截止丢弃
                row.append(f"{'—':>4}")
                continue
            v = '  —' if r['count'] is None else f"{r['count']:>3}"
            if r['future']:
                v += '*'
            row.append(f"{v:>4}")
        print(f"{hour:02d}:00 | " + " ".join(row))
    print("(* = 未来时间，仅页面显示 0，不应入库；— = 该小时被时效截止丢弃)")


def print_daily_summary(records, db=None):
    """每日体检：非零格数 / 合计，标出疑似被网站清零的日子

    写库前的最后一道人工核对。滚动首页会在 14 天边界处清零，表现为"某天前若干
    小时全是 0"。传入 db（本地库快照）可区分两种情况：
      - 窗口被时效截止截断（库里其实已有更全的数据）→ 提示无需处理，不告警；
      - 真的被网站清零（库里也没有更全的数据）→ 告警。
    """
    by_date = {}
    for r in records:
        by_date.setdefault(r['date_et'], []).append(r)
    # 本地库按日的非零格数
    db_nz = {}
    for (d, _h), v in (db or {}).items():
        if v:
            db_nz[d] = db_nz.get(d, 0) + 1

    print(f"\n=== 每日体检（写库前核对） ===")
    print(f"{'日期':<12}{'非零格':>7}{'合计':>7}  状态")
    for d in sorted(by_date):
        day = [r for r in by_date[d] if not r['future'] and r['count'] is not None]
        if not day:
            print(f"{d:<12}{'-':>7}{'-':>7}  （全部为未来/空值，不入库）")
            continue
        nz = sum(1 for r in day if r['count'] > 0)
        total = sum(r['count'] for r in day)
        known = db_nz.get(d, 0)
        if known > nz:
            flag = f"库内已有 {known} 个非零格，本窗口被截断，无需处理"
        elif nz == 0:
            flag = "🔴 全零 —— 疑似被网站清零，请先核对再入库"
        elif nz <= 2:
            flag = "⚠️ 非零格过少 —— 疑似边缘清零，请人工核对"
        else:
            flag = ""
        print(f"{d:<12}{nz:>7}{total:>7}  {flag}")


def _load_db_counts():
    """读取本地原始库 tweet_counts → {(date_et, hour): tweet_count}"""
    import sqlite3
    from scripts.data_fetcher.config import DB_PATH

    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    db = {}
    for ot, tc in conn.execute("SELECT original_time, tweet_count FROM tweet_counts"):
        d, h = ot.split(" ")
        db[(d, int(h.split(":")[0]))] = tc
    conn.close()
    return db


def check_against_db(records, summary_only=False):
    """对比模式：网页 vs 本地库（只读）"""
    db = _load_db_counts()
    matched = diff = missing = 0
    print("\n=== 与本地库 tweet_counts 对比（仅过去时间、有值的小时） ===")
    for r in records:
        if r['future'] or r['count'] is None:
            continue
        key = (r['date_et'], r['hour'])
        if key not in db:
            missing += 1
            if not summary_only:
                print(f"  ➕ 本地库缺 {r['date_et']} {r['hour']:02d}:00 → 网页={r['count']}")
            continue
        if db[key] == r['count']:
            matched += 1
        else:
            diff += 1
            if not summary_only:
                print(f"  ⚠️ 不一致 {r['date_et']} {r['hour']:02d}:00: "
                      f"网页={r['count']} 本地库={db[key]}")
    print(f"  一致: {matched}  不一致: {diff}  本地库缺: {missing}")


def save_to_db(records, fill_only=True, apply=False):
    """回填本地库

    fill_only=True（保守，推荐）: 只处理本地为 0 或缺失的格子——修复'定格的假 0'，
        绝不覆盖已确认的非零值（muskmeter 会追溯修订历史，覆盖有风险）
    fill_only=False（覆盖式）: 网页数据为准，值不同即覆盖

    apply=False 时只打印将执行的动作，不写库。
    返回 (inserted, updated, skipped_diff)
    """
    import sqlite3
    from scripts.data_fetcher.config import DB_PATH

    ABNORMAL = 805  # 与 import_tweets.py 相同的异常值过滤
    db = _load_db_counts()
    inserted = updated = skipped_diff = 0
    actions = []  # (action, original_time, old, new)

    for r in records:
        if r['future'] or r['count'] is None or r['count'] == ABNORMAL:
            continue
        key = (r['date_et'], r['hour'])
        original_time = f"{r['date_et']} {r['hour']:02d}:00"
        count = r['count']

        if key not in db:
            actions.append(('insert', original_time, None, count))
        elif db[key] != count:
            if fill_only and db[key] != 0:
                skipped_diff += 1
                continue
            actions.append(('update', original_time, db[key], count))

    if apply:
        # 与解析端一致：页面小时全年按 UTC-4 换算（网页小时 + 4 = UTC）
        tz = PAGE_TZ
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        for action, original_time, old, count in actions:
            if action == 'insert':
                dt_et = datetime.strptime(original_time, '%Y-%m-%d %H:%M').replace(tzinfo=tz)
                dt_utc = dt_et.astimezone(timezone.utc)
                cur.execute(
                    "INSERT OR IGNORE INTO tweet_counts "
                    "(original_time, utc_time, timestamp_unix_utc, tweet_count) "
                    "VALUES (?, ?, ?, ?)",
                    (original_time, dt_utc.isoformat(timespec='seconds'),
                     int(dt_utc.timestamp()), count))
                inserted += cur.rowcount
            else:
                cur.execute(
                    "UPDATE tweet_counts SET tweet_count = ? "
                    "WHERE original_time = ?", (count, original_time))
                updated += 1
        conn.commit()
        conn.close()
    else:
        for action, original_time, old, count in actions:
            if action == 'insert':
                print(f"  ➕ 新增 {original_time} → {count}")
            else:
                print(f"  ✏️ 修正 {original_time}: {old} → {count}")
        if not actions:
            print("  （无需修改，本地库已是最新）")

    print(f"\n  汇总: 新增 {len([a for a in actions if a[0]=='insert'])}, "
          f"修正 {len([a for a in actions if a[0]=='update'])}, "
          f"保守跳过 {skipped_diff}")
    return inserted, updated, skipped_diff


def replace_window_atomic(records, apply=False):
    """整窗替换：调用方必须已抓全并校验通过；这里只负责一次事务内删除+写入。

    与 save_to_db 的逐行 UPDATE 不同，本函数按页面原始时间作唯一键：
    同一事务里删掉旧行、再按固定 UTC-4 重新插入。任何一步失败整体回滚，
    绝不会出现"删了没写回"。

    返回 (写入行数, 新增行数, 替换行数)
    """
    import sqlite3
    from scripts.data_fetcher.config import DB_PATH

    ABNORMAL = 805
    items = {}
    for r in records:
        if r['future'] or r['count'] is None or r['count'] == ABNORMAL:
            continue
        key = (r['date_et'], r['hour'])
        original_time = f"{r['date_et']} {r['hour']:02d}:00"
        dt_page = datetime.strptime(original_time, '%Y-%m-%d %H:%M').replace(tzinfo=PAGE_TZ)
        dt_utc = dt_page.astimezone(timezone.utc)
        items[key] = (original_time, dt_utc.isoformat(timespec='seconds'),
                      int(dt_utc.timestamp()), r['count'])

    if not items:
        raise RuntimeError("整窗替换为 0 条记录，拒绝执行（防止清空数据）")

    if not apply:
        print(f"  （预览）待写入 {len(items)} 行，未动数据库")
        return len(items), 0, 0

    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute("BEGIN IMMEDIATE")
        keys = list(items.keys())
        old = {}
        # 先记录旧值，用于统计和事后逐行校验
        for i in range(0, len(keys), 500):
            chunk = keys[i:i + 500]
            ph = ','.join(['?'] * len(chunk))
            for ot, c in conn.execute(
                    f"SELECT original_time, tweet_count FROM tweet_counts "
                    f"WHERE original_time IN ({ph})",
                    [f"{d} {h:02d}:00" for d, h in chunk]):
                old[ot] = c

        # 删除只针对本次会被重新写入的键，缺失/异常格子的旧行原样保留
        for i in range(0, len(keys), 500):
            chunk = keys[i:i + 500]
            conn.executemany(
                "DELETE FROM tweet_counts WHERE original_time = ?",
                [(f"{d} {h:02d}:00",) for d, h in chunk])

        conn.executemany(
            "INSERT INTO tweet_counts "
            "(original_time, utc_time, timestamp_unix_utc, tweet_count) "
            "VALUES (?, ?, ?, ?)", list(items.values()))

        # 逐行校验写入结果；任一不符立即抛错，事务整体回滚
        bad = []
        for key, (ot, _utc_s, unix_ts, count) in items.items():
            row = conn.execute(
                "SELECT tweet_count, timestamp_unix_utc FROM tweet_counts "
                "WHERE original_time = ?", (ot,)).fetchone()
            if row is None or row[0] != count or row[1] != unix_ts:
                bad.append(ot)
        if bad:
            raise RuntimeError(f"写入校验失败 {len(bad)} 行，事务回滚：{bad[:3]}")

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    inserted, updated = len(items) - len(old), len(old)
    print(f"  整窗写入完成：{len(items)} 行（新增 {inserted}，替换 {updated}），事务已提交")
    return len(items), inserted, updated


def main():
    parser = argparse.ArgumentParser(description="muskmeter 推文小时计数爬虫")
    parser.add_argument('--url', default=None,
                        help='完整页面 URL（不传则用 start/end 或默认最近 7 天窗口）')
    parser.add_argument('--start', type=int, help='窗口起点 unix 时间戳')
    parser.add_argument('--end', type=int, help='窗口终点 unix 时间戳（默认=现在）')
    parser.add_argument('--html', help='离线解析本地保存的 HTML 文件（不联网）')
    parser.add_argument('--save', action='store_true',
                        help='把差异写回本地库（默认只打印差异）')
    parser.add_argument('--fill-only', action='store_true',
                        help='配合 --save：保守回填，只写本地为 0/缺失的格子，'
                             '不覆盖已确认的非零值（推荐，muskmeter 会修订历史）')
    parser.add_argument('--push', action='store_true',
                        help='把解析出的小时推文推送到 PA 线上库'
                             '（POST /collect/tweets，需 --key 或环境变量 COLLECT_KEY）')
    parser.add_argument('--push-url', default='https://13de11.pythonanywhere.com/collect/tweets',
                        help='PA 推送端点地址')
    parser.add_argument('--key', default=os.environ.get('COLLECT_KEY', ''),
                        help='采集端点秘钥（也可用环境变量 COLLECT_KEY）')
    parser.add_argument('--max-age-days', type=int, default=None,
                        help='手动指定时效截止天数（0 = 不截止）。不传则自动判断：'
                             '滚动首页 8 天，显式历史窗口不截止')
    parser.add_argument('--check', action='store_true', help='仅对比汇总，不列明细')
    args = parser.parse_args()

    # 确定 URL：--url 优先，其次 --start/--end 拼接，都没传用默认滚动窗口
    if args.url:
        url = args.url
    elif args.start:
        end = args.end or int(time.time())
        url = (f"{DEFAULT_BASE}?start={args.start}&end={end}"
               "&eventType=weekly&source=3")
    else:
        url = _default_url()

    # 从 URL 提取 end 参数（用于日期倒推）
    m = re.search(r'[?&]end=(\d+)', url)
    if not m:
        raise SystemExit("URL 中缺少 end 参数")
    end_ts = int(m.group(1))

    if args.html:
        html = Path(args.html).read_text(encoding='utf-8')
    else:
        print(f"🌐 抓取: {url}")
        html = fetch_html(url)
        print(f"✅ 抓取成功，{len(html):,} 字符")

    title, records = parse_heatmap(html, end_ts)

    # ---- 时效门禁（只对滚动首页生效，见 MAX_PUSH_AGE_SECONDS 注释） ----
    explicit_window = bool(args.start) or (
        bool(args.url) and (time.time() - end_ts) > 86400)
    if args.max_age_days is not None:
        max_age = args.max_age_days * 86400
    else:
        max_age = 0 if explicit_window else MAX_PUSH_AGE_SECONDS

    if max_age:
        cutoff = time.time() - max_age
        dropped = sum(1 for r in records if not r['future'] and r['ts_utc'] < cutoff)
        records = [r for r in records if r['future'] or r['ts_utc'] >= cutoff]
        if dropped:
            print(f"  ⚠️ 丢弃 {dropped} 条超过 {max_age // 86400} 天的边缘小时"
                  f"（滚动首页最边缘被网站清零显示）")
    else:
        why = '手动 --max-age-days 0' if args.max_age_days is not None else '显式历史窗口'
        print(f"  ℹ️ {why}：不做时效截止（网站对显式窗口不清零）")

    print(f"\n📌 页面事件: {title}")
    print(f"📊 解析出 {len(records)} 条 (日期×小时) 记录")

    # 写库/推送前先做每日体检，让清零痕迹在落库前暴露出来
    if args.save or args.push:
        try:
            db_snapshot = _load_db_counts()
        except Exception as e:  # GA runner 上没有本地库，属正常
            db_snapshot = None
            print(f"  （体检未对照本地库：{e}）")
        print_daily_summary(records, db_snapshot)

    if args.save:
        mode = '保守回填（fill-only，只修 0/缺失）' if args.fill_only \
            else '覆盖式（网页数据为准）'
        print(f"\n=== 回填本地库 · {mode} ===")
        save_to_db(records, fill_only=args.fill_only, apply=True)

    if args.push:
        # 推送到 PA 线上库：只推最近 8 天、过去时间且有值的小时
        # （线上每小时跑，只需新增；全窗口重推会把 payload 撑大且无意义）
        push_cutoff = time.time() - MAX_PUSH_AGE_SECONDS
        hours = [[r['ts_utc'], r['count']] for r in records
                 if not r['future'] and r['count'] is not None
                 and r['ts_utc'] >= push_cutoff]
        if not args.key:
            raise SystemExit("❌ 缺少秘钥：--key 或环境变量 COLLECT_KEY")
        import requests
        print(f"\n=== 推送到线上（{args.push_url}），共 {len(hours)} 小时 ===")
        resp = requests.post(
            args.push_url,
            json={'hours': hours},
            headers={'X-Collect-Key': args.key},
            timeout=60)
        print(f"HTTP {resp.status_code}: {resp.text[:200]}")

    if not args.save and not args.push:
        if args.check:
            check_against_db(records, summary_only=True)
        else:
            print_matrix(records)
            mode = '保守回填（fill-only，只修 0/缺失）' if args.fill_only \
                else '覆盖式（网页数据为准）'
            print(f"\n=== 回填预览 · {mode}（未写库） ===")
            save_to_db(records, fill_only=args.fill_only, apply=False)
            print("\n(确认无误后加 --save 执行)" if args.fill_only else
                  "\n(覆盖式会改写 muskmeter 已修订的历史值，建议改用 --save --fill-only)")


if __name__ == '__main__':
    main()

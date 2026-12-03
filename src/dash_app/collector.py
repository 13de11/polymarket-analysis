"""
线上数据采集器（与 Dash 应用同进程，部署在 PythonAnywhere）

背景：PA 免费版没有小时级定时任务、外网白名单不放行 muskmeter.live，
因此采用「外部 cron 触发 + Web 端点就地采集」的架构：
- 价格：PA 可直连 Polymarket API（已实测），由外部免费 cron（如 cron-job.org）
  每小时 GET /collect/prices?key=<COLLECT_KEY> 触发
- 推文：muskmeter 只能从能访问它的机器抓（用户本地），本地爬虫解析后
  POST /collect/tweets?key=<COLLECT_KEY> 推送到这里

部署要求（PA Web → WSGI 配置文件里设置）：
    os.environ['COLLECT_KEY'] = '你的秘钥'
未设置 COLLECT_KEY 时端点返回 404（功能关闭）。

价格采集逻辑：
- 活跃事件 = events.end_date >= now（PA 精简库内已有的事件；新事件需本地周更同步）
- token 从 market_tokens 表取（build_final_db 随库携带，不依赖 Gamma API）
- 每次拉每市场最近 2 小时 1 分钟价（上小时重算保证完整），
  按小时聚合 price_last / price_avg，INSERT OR REPLACE 到 price_hourly
"""

import os
import json
import hmac
import time
import sqlite3
from datetime import datetime, timedelta, timezone

from flask import jsonify, request

# data_loader 导入时会把项目根目录加入 sys.path
from src.dash_app.utils.data_loader import DB_PATH

CLOB_BASE = "https://clob.polymarket.com"
LOOKBACK_SECONDS = 2 * 3600   # 每次回看 2 小时（上一个小时重算，保证整点后数据完整）
RETRY = 3
# 端点总耗时上限：超过即返回已采部分。PA 免费版 Web 是单 worker，
# 若网络不通时每个市场磨蹭 60 秒 × 70 个市场会把 worker 拖死一个多小时，
# 后续所有请求（包括站点页面）都会排队。
COLLECT_DEADLINE_SECONDS = 240

# PA 免费版 Web 应用进程出网必须走 PA 内部代理（Bash console 自动配置了，
# Web 应用进程没有——不配置时连不上 Polymarket，表现为端点长时间无响应）。
# 在 WSGI 文件里设置：os.environ['COLLECT_PROXY'] = 'http://proxy.server:3128'
# 本地环境不设置即可（不影响直连）。
_collect_proxy = os.environ.get("COLLECT_PROXY", "")
if _collect_proxy:
    os.environ.setdefault("HTTP_PROXY", _collect_proxy)
    os.environ.setdefault("HTTPS_PROXY", _collect_proxy)


def _connect():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def _authorized() -> bool:
    key = os.environ.get("COLLECT_KEY", "")
    if not key:
        return False  # 未配置秘钥 = 功能关闭
    given = request.args.get("key", "") or request.headers.get("X-Collect-Key", "")
    return hmac.compare_digest(key, given)


def _http_get_json(url: str, params: dict):
    """GET JSON，复用项目的 http_client（带重试 + SSL 处理，本地代理环境已验证）"""
    try:
        from scripts.data_fetcher.http_client import get_json
        return get_json(url, params, retries=2, retry_delay=1.0, timeout=20)
    except Exception:
        return None


def _active_event_ids(conn) -> list:
    """优先取 end_date >= now 的事件；空窗期退回最近 7 天刚结束的事件。

    GA 价格任务只按这里返回的事件拉 token。若一段时间内没有新事件上线，
    PA 库里会一个"未结束事件"都没有，/collect/tokens 返回空列表，
    price-push 直接报"没有活跃市场的 token"并失败。这里做兜底：
    1) 有进行中事件 → 只返回它们（与原来行为完全一致）；
    2) 一个都没有 → 返回最近 7 天刚结束的事件；
    3) 连 7 天内也没有 → 返回库里最晚结束的 10 个事件（极端长期空窗兜底）。
    """
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=7)
    rows = conn.execute("SELECT id, slug, end_date FROM events").fetchall()
    active, recent = [], []
    for event_id, slug, end_date in rows:
        try:
            end_dt = datetime.fromisoformat(str(end_date).replace("Z", "+00:00"))
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            continue
        if end_dt >= now:
            active.append(event_id)
        elif end_dt >= cutoff:
            recent.append(event_id)
    if active:
        return active
    if recent:
        return recent
    # 极端情况：库里事件全部早已结束，取最晚的 10 个，避免再次返回空
    latest = sorted((r for r in rows if r[2]), key=lambda r: str(r[2]), reverse=True)[:10]
    return [r[0] for r in latest]


def collect_prices(limit_markets: int = None, backfill_hours: int = 2) -> dict:
    """增量拉活跃事件价格 → 小时聚合 → upsert price_hourly

    limit_markets: 只处理前 N 个市场（调试用，线上全量时不传）
    backfill_hours: 回看小时数（默认 2；补缺口时最多 23——CLOB 1min API 单次窗口上限 1 天）
    """
    backfill_hours = max(2, min(int(backfill_hours), 23))
    conn = _connect()
    try:
        event_ids = _active_event_ids(conn)
        if not event_ids:
            return {"ok": True, "message": "无活跃事件", "hours_written": 0}

        placeholders = ",".join(["?"] * len(event_ids))
        # 排序：按最近已知价格降序（"在打"的热门市场优先）。
        # 全量采集时若中途被超时掐断，最重要的市场已先采完；
        # limit_markets 调试时选中的也是最有代表性的市场。
        query = """
            SELECT m.id, m.slug, t.token_id
            FROM markets m
            JOIN market_tokens t ON t.market_id = m.id
            WHERE m.event_id IN (%s)
            ORDER BY (
                SELECT price_last FROM price_hourly p
                WHERE p.market_id = m.id
                ORDER BY hour_start_utc DESC LIMIT 1
            ) IS NULL, (
                SELECT price_last FROM price_hourly p
                WHERE p.market_id = m.id
                ORDER BY hour_start_utc DESC LIMIT 1
            ) DESC
        """ % placeholders
        if limit_markets:
            query += f" LIMIT {int(limit_markets)}"
        markets = conn.execute(query, event_ids).fetchall()
        if not markets:
            return {"ok": False, "message": "活跃事件无 market_tokens 映射（需本地周更同步新事件）"}

        now = int(time.time())
        start_ts = now - backfill_hours * 3600
        hours_written = errors = 0
        no_token = 0
        no_data = 0
        markets_done = 0
        timed_out = False
        deadline = time.time() + COLLECT_DEADLINE_SECONDS

        for market_id, slug, token_id in markets:
            if time.time() > deadline:
                timed_out = True
                break
            if not token_id:
                no_token += 1
                continue
            markets_done += 1
            data = _http_get_json(f"{CLOB_BASE}/prices-history", {
                "market": token_id, "fidelity": 1,
                "startTs": start_ts, "endTs": now,
            })
            if data is None:
                # 请求真失败（网络/超时）
                errors += 1
                continue
            history = data.get("history", []) or []
            if not history:
                # 请求成功但回看窗口内无成交（冷门市场的正常情况，不算错误）
                no_data += 1
                continue

            # 按小时分桶：price_last = 该小时最后一条，price_avg = 均值
            buckets = {}
            for point in history:
                ts, price = point.get("t"), point.get("p")
                if ts is None or price is None:
                    continue
                hour_start = ts - ts % 3600
                buckets.setdefault(hour_start, []).append((ts, float(price)))

            for hour_start, points in buckets.items():
                points.sort()
                price_last = points[-1][1]
                price_avg = sum(p for _, p in points) / len(points)
                conn.execute(
                    "INSERT OR REPLACE INTO price_hourly "
                    "(market_id, hour_start_utc, price_last, price_avg) VALUES (?, ?, ?, ?)",
                    (market_id, hour_start, price_last, price_avg))
                hours_written += 1
            # 逐市场提交：请求若被 PA 超时掐断，已采的数据也已落库，
            # 下一轮（lookback 重叠）会自动补齐剩余市场
            conn.commit()

        conn.commit()
        return {
            "ok": True,
            "active_events": len(event_ids),
            "markets_total": len(markets),
            "markets_done": markets_done,
            "hours_written": hours_written,
            "no_token": no_token,
            "no_data": no_data,
            "fetch_errors": errors,
            "timed_out": timed_out,
            "note": "已到单次时限，剩余市场下一轮自动补齐" if timed_out else None,
        }
    finally:
        conn.close()


def upsert_tweets(hours: list) -> int:
    """接收 [(timestamp_unix_utc, tweet_count), ...] 并 upsert 到 tweet_hourly"""
    conn = _connect()
    try:
        written = 0
        for item in hours:
            ts, count = int(item[0]), int(item[1])
            if ts <= 0 or count < 0:
                continue
            conn.execute(
                "INSERT OR REPLACE INTO tweet_hourly (timestamp_unix_utc, tweet_count) "
                "VALUES (?, ?)", (ts, count))
            written += 1
        conn.commit()
        return written
    finally:
        conn.close()


def register_collect_routes(server):
    """把采集端点挂到 Dash 底层的 Flask server 上"""

    @server.route("/collect/debug")
    def _collect_debug():
        if not _authorized():
            return jsonify({"ok": False, "error": "unauthorized"}), 404
        return jsonify({
            "COLLECT_KEY_set": bool(os.environ.get("COLLECT_KEY")),
            "COLLECT_PROXY": os.environ.get("COLLECT_PROXY", "(未设置)"),
            "HTTP_PROXY": os.environ.get("HTTP_PROXY", "(未设置)"),
            "HTTPS_PROXY": os.environ.get("HTTPS_PROXY", "(未设置)"),
            "database": str(DB_PATH),
        })

    @server.route("/collect/tokens")
    def _collect_tokens():
        """下发活跃市场的 token 映射 + 各市场最后有价格的钟点（给 GA 价格采集用，只读）

        last_hour 用于"缺口感知"：GitHub Actions 定时任务可能被延迟数小时，
        GA 端据此自动扩大回看范围，避免中间断档。
        """
        if not _authorized():
            return jsonify({"ok": False, "error": "unauthorized"}), 404
        try:
            conn = _connect()
            try:
                event_ids = _active_event_ids(conn)
                if not event_ids:
                    return jsonify({"ok": True, "tokens": []})
                placeholders = ",".join(["?"] * len(event_ids))
                rows = conn.execute(f"""
                    SELECT m.id, t.token_id,
                           (SELECT MAX(p.hour_start_utc) FROM price_hourly p
                            WHERE p.market_id = m.id) AS last_hour
                    FROM markets m
                    JOIN market_tokens t ON t.market_id = m.id
                    WHERE m.event_id IN ({placeholders})
                    ORDER BY m.id
                """, event_ids).fetchall()
                return jsonify({"ok": True, "tokens": [
                    {"market_id": r[0], "token_id": r[1], "last_hour": r[2]}
                    for r in rows]})
            finally:
                conn.close()
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)[:300]}), 500

    @server.route("/collect/prices-data", methods=["POST"])
    def _collect_prices_data():
        """接收 GA 采集的价格行并 upsert 到 price_hourly

        请求体: {"rows": [[market_id, hour_start_utc, price_last, price_avg], ...]}
        """
        if not _authorized():
            return jsonify({"ok": False, "error": "unauthorized"}), 404
        try:
            payload = request.get_json(force=True, silent=True) or {}
            rows = payload.get("rows", [])
            if not isinstance(rows, list) or not rows:
                return jsonify({"ok": False, "error": "rows 字段缺失或为空"}), 400
            conn = _connect()
            try:
                written = 0
                for item in rows:
                    market_id, hour_start, price_last, price_avg = item
                    conn.execute(
                        "INSERT OR REPLACE INTO price_hourly "
                        "(market_id, hour_start_utc, price_last, price_avg) "
                        "VALUES (?, ?, ?, ?)",
                        (str(market_id), int(hour_start),
                         float(price_last), float(price_avg)))
                    written += 1
                conn.commit()
                return jsonify({"ok": True, "written": written})
            finally:
                conn.close()
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)[:300]}), 500

    @server.route("/collect/prices")
    def _collect_prices():
        if not _authorized():
            return jsonify({"ok": False, "error": "unauthorized"}), 404
        try:
            limit = request.args.get("limit")
            backfill = request.args.get("backfill_hours")
            result = collect_prices(
                limit_markets=int(limit) if limit else None,
                backfill_hours=int(backfill) if backfill else 2)
            status = 200 if result.get("ok") else 500
            return jsonify(result), status
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)[:300]}), 500

    @server.route("/collect/tweets", methods=["POST"])
    def _collect_tweets():
        if not _authorized():
            return jsonify({"ok": False, "error": "unauthorized"}), 404
        try:
            payload = request.get_json(force=True, silent=True) or {}
            hours = payload.get("hours", [])
            if not isinstance(hours, list) or not hours:
                return jsonify({"ok": False, "error": "hours 字段缺失或为空"}), 400
            written = upsert_tweets(hours)
            return jsonify({"ok": True, "written": written})
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)[:300]}), 500

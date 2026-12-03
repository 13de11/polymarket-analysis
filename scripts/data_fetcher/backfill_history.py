#!/usr/bin/env python3
"""
历史批量回填：分段抓 muskmeter，逐段 fill-only 回填本地库

为什么要分段：muskmeter 页面一次渲染 start-7d ~ end（约 15~25 天），
窗口太长会丢列；且窗口 end 那天会被截断。

段之间首尾相接（下段 start = 上段 end），让上段被截断的那天由下段补全。

数据起点：muskmeter 最早只有 2026-01-11 的数据（实测更早日期页面全 0，
2024/2025 整年空表），所以默认起点写死为这一天。

用法：
  python scripts/data_fetcher/backfill_history.py                     # 只报告，不写库
  python scripts/data_fetcher/backfill_history.py --apply             # 实际写入（fill-only）
  python scripts/data_fetcher/backfill_history.py --start 2026-01-11 --end 2026-03-31 --step 18 --apply
  python scripts/data_fetcher/backfill_history.py --apply --fill-only false   # 覆盖式（慎用）
"""
import argparse
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from scripts.data_fetcher import fetch_muskmeter as fm

DEFAULT_START = '2026-01-11'   # muskmeter 数据起点（实测更早日期全 0）
TZ = fm.PAGE_TZ                # 页面固定 UTC-4，不随夏令时变化（网页小时 + 4 = UTC）


def _ts(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=TZ).timestamp())


def build_segments(start: date, end: date, step: int):
    """首尾相接切段：[(d0, d1), (d1, d2), ...]，最后一段收到 end"""
    segs = []
    cur = start
    while cur < end:
        nxt = min(cur + timedelta(days=step), end)
        segs.append((cur, nxt))
        cur = nxt
    return segs


def main():
    ap = argparse.ArgumentParser(description="muskmeter 历史批量回填")
    ap.add_argument('--start', default=DEFAULT_START, help='起始日期 YYYY-MM-DD')
    ap.add_argument('--end', default=None, help='结束日期（默认今天，按页面固定 UTC-4）')
    ap.add_argument('--step', type=int, default=18, help='每段天数（默认 18）')
    ap.add_argument('--sleep', type=float, default=2.0, help='段间隔秒数')
    ap.add_argument('--apply', action='store_true', help='实际写库（默认只报告）')
    ap.add_argument('--fill-only', default='true',
                    help='true=只补 0/缺失（默认，安全）；false=覆盖式')
    args = ap.parse_args()

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end) if args.end else datetime.now(TZ).date()
    fill_only = args.fill_only.lower() not in ('false', '0', 'no')

    segs = build_segments(start, end, args.step)
    print(f"批量回填 {start} ~ {end}（{(end - start).days} 天），"
          f"共 {len(segs)} 段 × {args.step} 天")
    print(f"模式：{'保守回填（只修 0/缺失）' if fill_only else '覆盖式（网页为准）'}"
          f"{' · 实际写库' if args.apply else ' · 仅预览'}\n")

    merged = {}
    failed = []
    for i, (a, b) in enumerate(segs, 1):
        url = (f"{fm.DEFAULT_BASE}?start={_ts(a)}&end={_ts(b)}"
               "&eventType=weekly&source=3")
        try:
            html = fm.fetch_html(url)
            _title, recs = fm.parse_heatmap(html, _ts(b))
        except Exception as e:
            failed.append((a, b, f"{type(e).__name__}: {str(e)[:100]}"))
            print(f"[{i:02d}/{len(segs)}] {a} ~ {b}  ❌ {type(e).__name__}: {str(e)[:80]}")
            continue
        added = 0
        lo, hi = a.isoformat(), b.isoformat()
        for r in recs:
            # 页面会往前多渲染 7 天"上下文列"，那段在 muskmeter 上没有数据（全 0），
            # 必须裁掉，否则会把假 0 当新增写进库
            if not (lo <= r['date_et'] <= hi):
                continue
            k = (r['date_et'], r['hour'])
            if k not in merged:
                added += 1
            merged[k] = r
        print(f"[{i:02d}/{len(segs)}] {a} ~ {b}  页面 {len(recs)} 条，"
              f"范围内新增格 {added}")
        time.sleep(args.sleep)

    records = [r for r in merged.values() if not r['future']]
    print(f"\n合并去重：{len(merged)} 格 → 过去时间 {len(records)} 格"
          f"（未来 {len(merged) - len(records)} 格已排除）")

    try:
        db = fm._load_db_counts()
    except Exception as e:
        db = None
        print(f"（无法读取本地库做对照：{e}）")

    fm.print_daily_summary(records, db)

    print(f"\n=== 回填本地库（{'fill-only' if fill_only else '覆盖式'}）"
          f"{'' if args.apply else ' · 预览，未写库'} ===")
    fm.save_to_db(records, fill_only=fill_only, apply=args.apply)

    if failed:
        print(f"\n⚠️ {len(failed)} 段失败（可单独重跑）：")
        for a, b, e in failed:
            print(f"  {a} ~ {b}: {e}")
    else:
        print(f"\n✅ {len(segs)} 段全部成功")


if __name__ == '__main__':
    main()

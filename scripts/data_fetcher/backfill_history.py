#!/usr/bin/env python3
"""
历史批量回填：分段抓 muskmeter，两种写库方式

为什么要分段：muskmeter 页面一次渲染 start-7d ~ end（约 15~25 天），
窗口太长会丢列/超时；分段首尾相接（下段 start = 上段 end），
让上段被截断的那天由下段补全。实测 10 天一段稳定。

数据起点：muskmeter 最早只有 2026-01-11 的数据（实测更早日期页面全 0，
2024/2025 整年空表），所以默认起点写死为这一天。

两种模式：
  1) 保守回填（默认，--fill-only true）：只补 0/缺失，逐行写入，适合日常小补。
  2) 整窗替换（--replace）：先抓全并校验，成功后才在**一个事务**里删除+写入；
     任一段抓取失败 / 覆盖不完整就整体放弃，绝不"删了没写回"。
     用于修复已写错的时间（如 2026-11-01 后按 UTC-5 存的 524 行）和补断档。

用法：
  python scripts/data_fetcher/backfill_history.py                          # 只报告，不写库
  python scripts/data_fetcher/backfill_history.py --apply                  # 保守回填（fill-only）
  python scripts/data_fetcher/backfill_history.py --start 2026-01-11 --end 2026-03-31 --apply
  python scripts/data_fetcher/backfill_history.py --replace --start 2026-11-01 --apply
  python scripts/data_fetcher/backfill_history.py --replace --start 2026-11-01 --end 2026-12-02 --apply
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
ABNORMAL = 805                 # 与 import_tweets.py 相同的异常值过滤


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


def _segment_url(a: date, b: date) -> str:
    return f"{fm.DEFAULT_BASE}?start={_ts(a)}&end={_ts(b)}&eventType=weekly&source=3"


def fetch_all(segs, retries, sleep):
    """抓全部段落，带重试。返回 (merged, failed)。

    merged 的 key 是 (页面日期, 小时)，value 里保留 count（可能是 None，
    供覆盖率校验使用）。失败段落记入 failed，调用方据此决定是否放弃写库。
    """
    merged = {}
    failed = []
    for i, (a, b) in enumerate(segs, 1):
        url = _segment_url(a, b)
        recs = None
        err = ''
        for attempt in range(1, retries + 1):
            try:
                html = fm.fetch_html(url)
                _title, recs = fm.parse_heatmap(html, _ts(b))
                break
            except Exception as e:
                err = f"{type(e).__name__}: {str(e)[:100]}"
                if attempt < retries:
                    time.sleep(sleep)
        if recs is None:
            failed.append((a, b, err))
            print(f"[{i:02d}/{len(segs)}] {a} ~ {b}  ❌ {err}")
            continue

        added = 0
        lo, hi = a.isoformat(), b.isoformat()
        for r in recs:
            # 页面会往前多渲染 7 天"上下文列"，那段在 muskmeter 上没有数据（全 0），
            # 必须裁掉，否则会把假 0 当新增写进库。右边界开区间，避免跨段重复。
            if not (lo <= r['date_et'] < hi):
                continue
            if r['future']:
                continue
            k = (r['date_et'], r['hour'])
            if k not in merged:
                added += 1
            merged[k] = r
        print(f"[{i:02d}/{len(segs)}] {a} ~ {b}  页面 {len(recs)} 条，"
              f"范围内新增格 {added}")
        time.sleep(sleep)
    return merged, failed


def validate_coverage(merged, start: date, end_exclusive: date):
    """整窗替换前的硬门槛：每天必须满 24 个小时格"""
    problems = []
    d = start
    while d < end_exclusive:
        ds = d.isoformat()
        hours = {h for (day, h) in merged if day == ds}
        missing = [h for h in range(24) if h not in hours]
        if missing:
            problems.append((ds, missing))
        d += timedelta(days=1)
    return problems


def compare_with_db(records):
    """只报告差异，不阻断（muskmeter 会追溯修订历史）"""
    try:
        db = fm._load_db_counts()
    except Exception as e:
        print(f"（无法读取本地库做对照：{e}）")
        return
    same = diff = missing = 0
    samples = []
    for r in records:
        k = (r['date_et'], r['hour'])
        if k not in db:
            missing += 1
        elif db[k] == r['count']:
            same += 1
        else:
            diff += 1
            if len(samples) < 5:
                samples.append((k, db[k], r['count']))
    print(f"与本地库对照：相同 {same}，数值不同 {diff}，库中缺 {missing}")
    for k, old, new in samples:
        print(f"  ⚠️ {k[0]} {k[1]:02d}:00 本地={old} 网页={new}")


def run_replace(args, start: date, end: date):
    """整窗替换：抓全 → 校验 → 单事务删+写"""
    end_exclusive = end + timedelta(days=1)   # end 当天也算进去
    segs = build_segments(start, end_exclusive, args.step)
    print(f"整窗替换 {start} ~ {end}（共 {(end_exclusive - start).days} 天），"
          f"{len(segs)} 段 × {args.step} 天")
    print(f"模式：{'实际写库' if args.apply else '仅预览，不写库'}\n")

    merged, failed = fetch_all(segs, args.retries, args.sleep)
    if failed:
        print(f"\n❌ {len(failed)} 段抓取失败，整窗放弃（数据库未做任何改动）：")
        for a, b, e in failed:
            print(f"  {a} ~ {b}: {e}")
        return

    problems = validate_coverage(merged, start, end_exclusive)
    if problems:
        print(f"\n❌ {len(problems)} 天覆盖不完整，整窗放弃（数据库未做任何改动）：")
        for ds, holes in problems[:20]:
            print(f"  {ds}: 缺 {len(holes)} 小时 {holes[:8]}")
        return

    records = [r for r in merged.values()
               if r['count'] is not None and r['count'] != ABNORMAL]
    print(f"\n✅ 抓取与覆盖校验通过：{(end_exclusive - start).days} 天 × 24 小时，"
          f"有效记录 {len(records)} 格")
    compare_with_db(records)

    print(f"\n=== 单事务整窗删除+写入"
          f"{'' if args.apply else ' · 预览，未写库'} ===")
    n, ins, upd = fm.replace_window_atomic(records, apply=args.apply)
    print(f"结果：{n} 行（新增 {ins}，替换 {upd}）")


def main():
    ap = argparse.ArgumentParser(description="muskmeter 历史批量回填")
    ap.add_argument('--start', default=DEFAULT_START, help='起始日期 YYYY-MM-DD')
    ap.add_argument('--end', default=None, help='结束日期（默认今天，按页面固定 UTC-4）')
    ap.add_argument('--step', type=int, default=10, help='每段天数（默认 10，实测稳定）')
    ap.add_argument('--sleep', type=float, default=2.0, help='段间隔秒数')
    ap.add_argument('--retries', type=int, default=3, help='每段失败重试次数')
    ap.add_argument('--apply', action='store_true', help='实际写库（默认只报告）')
    ap.add_argument('--fill-only', default='true',
                    help='true=只补 0/缺失（默认，安全）；false=覆盖式')
    ap.add_argument('--replace', action='store_true',
                    help='整窗替换：抓全校验后单事务删除+写入（修复错位时间/断档）')
    args = ap.parse_args()

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end) if args.end else datetime.now(TZ).date()
    fill_only = args.fill_only.lower() not in ('false', '0', 'no')

    if args.replace:
        run_replace(args, start, end)
        return

    segs = build_segments(start, end + timedelta(days=1), args.step)
    print(f"批量回填 {start} ~ {end}（{(end - start).days} 天），"
          f"共 {len(segs)} 段 × {args.step} 天")
    print(f"模式：{'保守回填（只修 0/缺失）' if fill_only else '覆盖式（网页为准）'}"
          f"{' · 实际写库' if args.apply else ' · 仅预览'}\n")

    merged, failed = fetch_all(segs, args.retries, args.sleep)
    records = [r for r in merged.values() if not r['future']]

    if failed:
        print(f"\n⚠️ {len(failed)} 段失败（可单独重跑）：")
        for a, b, e in failed:
            print(f"  {a} ~ {b}: {e}")

    try:
        db = fm._load_db_counts()
    except Exception as e:
        db = None
        print(f"（无法读取本地库做对照：{e}）")

    fm.print_daily_summary(records, db)

    print(f"\n=== 回填本地库（{'fill-only' if fill_only else '覆盖式'}）"
          f"{'' if args.apply else ' · 预览，未写库'} ===")
    fm.save_to_db(records, fill_only=fill_only, apply=args.apply)

    if not failed:
        print(f"\n✅ {len(segs)} 段全部成功")


if __name__ == '__main__':
    main()

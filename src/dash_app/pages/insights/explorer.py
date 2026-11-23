"""
推文探索器 - 独立模块
- UI 构建
- 3 个回调（事件下拉 / 模式切换 / 数据更新）

IN-7：把原 update_tweet_explorer（约 180 行）里的计算逻辑拆成两个模块级纯函数
      _resolve_range / _compute_stats，回调只保留「守卫 + 编排 + 渲染」。
"""

from dash import html, dcc, Input, Output, callback, no_update
import plotly.graph_objects as go
import pandas as pd
from datetime import datetime, timedelta, timezone

from src.dash_app.utils.stats_loader import (
    get_event_timeline_events,
    get_tweet_matrix,
    get_event_time_range,
    get_latest_data_hour,
)
from src.dash_app.utils.data_loader import get_event_end_ts


# 单元格三种状态（区别于原来的「活跃/不活跃」两态）：
#   IN     —— 在统计期内，正常着色
#   PAST   —— 统计期外、但时间已经过去（事件开始前 / 结束后的日期）
#   FUTURE —— 时间还没到（7d/30d 模式下的今天剩余小时、进行中事件的未来时段）
_ST_IN = 'in'
_ST_PAST = 'past'
_ST_FUTURE = 'future'

# 两档灰要能一眼分开：期外已过用中等灰，未来用很淡的灰（偏冷，与 0 条的淡绿区分开）
_COLOR_PAST = '#dee2e6'
_COLOR_FUTURE = '#eef1f3'

# 单格描边（html.Table 才能做，这是换掉 Plotly Table 的主要原因）
_BORDER_NOW = '2px solid #f59f00'      # 橙框：当前小时
_BORDER_START = '2px solid #1c7ed6'    # 蓝框：事件开始那一格


# ========== 纯计算辅助（IN-7 拆出） ==========

def _resolve_range(mode, event_id, start_date, end_date, today):
    """
    把筛选模式折算成「取数区间 + 统计期」。

    Args:
        mode: 'event' / '7d' / '30d' / '90d' / 'custom'
        event_id: 事件 id（mode='event' 时有值）
        start_date, end_date: 自定义模式的日期（DatePickerSingle 的值）
        today: datetime.date，相对区间的基准日

    Returns:
        dict:
            'start'         : str | None        传给 get_tweet_matrix 的起点
            'end'           : str | None        传给 get_tweet_matrix 的终点
            'stat_start_dt' : Timestamp | None  统计期起点（None = 全部着色）
            'stat_end_dt'   : Timestamp | None  统计期终点（已减 1 小时）

    说明：get_event_time_range 全流程只调用一次（原实现同一 event_id 查了两次库）。
    """
    ev_start, ev_end = (None, None)
    if mode == 'event' and event_id:
        ev_start, ev_end = get_event_time_range(event_id)

    if mode == 'event' and event_id:
        start, end = ev_start, ev_end
    elif mode == '7d':
        start = (today - timedelta(days=7)).isoformat()
        end = today.isoformat()
    elif mode == '30d':
        start = (today - timedelta(days=30)).isoformat()
        end = today.isoformat()
    elif mode == '90d':
        start = (today - timedelta(days=90)).isoformat()
        end = today.isoformat()
    elif mode == 'custom':
        start = start_date.strftime('%Y-%m-%d') if start_date else None
        end = end_date.strftime('%Y-%m-%d') if end_date else None
    else:
        start = None
        end = None

    if mode == 'event' and ev_start:
        stat_start_dt = pd.to_datetime(ev_start)
        stat_end_dt = pd.to_datetime(ev_end) - pd.Timedelta(hours=1)
    else:
        stat_start_dt = None
        stat_end_dt = None

    return {
        'start': start,
        'end': end,
        'stat_start_dt': stat_start_dt,
        'stat_end_dt': stat_end_dt,
    }


def _compute_stats(df, stat_start_dt, stat_end_dt):
    """
    把推文矩阵 df 折算成渲染所需的全部统计量（纯 pandas，无 dash 依赖）。

    Args:
        df: get_tweet_matrix 的原始输出（date / hour / tweet_count）
        stat_start_dt, stat_end_dt: 统计期；两者为 None 时表示「全部着色」

    Returns:
        dict:
            pivot        : DataFrame    小时 × 日期 的推文矩阵
            active       : DataFrame    与 pivot 同形的布尔表（该格是否计入统计）
            hours        : list[int]    0-23
            dates        : list[str]    日期标签（已排序）
            row_avg      : Series       每个小时在活跃单元格上的均值
            col_total    : Series       每个日期在活跃单元格上的合计
            total_tweets : int          活跃单元格推文总数
            max_val      : int          活跃单元格最大值（全空时兜底 1，避免除零）
            avg_per_hour : float        活跃口径均值 = 活跃总数/活跃格数（F4 统一口径）
            peak_hour    : Series|None  峰值所在行
            days_count   : int          覆盖天数
            trend        : str          '↑' / '↓' / '→' / '—'

    active 这张布尔表同时解决了「统计」和「着色」两处的判断，
    所以统计期谓词不需要外露成第三个函数。
    """
    pivot = df.pivot_table(
        index='hour',
        columns='date',
        values='tweet_count',
        fill_value=0,
        aggfunc='sum'
    )
    pivot = pivot.sort_index(axis=1)

    hours = [int(h) for h in pivot.index.tolist()]
    dates = [d for d in pivot.columns.tolist()]

    # 当前 UTC 时刻（naive，与 stat_start_dt / stat_end_dt 同口径比较）
    now_dt = pd.Timestamp(datetime.now(timezone.utc).replace(tzinfo=None))

    def _cell_state(date_str, hour_int):
        """单格三态判定：未来 > 统计期内 > 期外已过（顺序不能换）"""
        try:
            cell_dt = pd.to_datetime(date_str) + pd.Timedelta(hours=hour_int)
        except (ValueError, TypeError):
            return _ST_IN
        if cell_dt > now_dt:
            return _ST_FUTURE
        if stat_start_dt is None or stat_end_dt is None:
            return _ST_IN
        return _ST_IN if stat_start_dt <= cell_dt <= stat_end_dt else _ST_PAST

    state = pd.DataFrame(
        [[_cell_state(dates[j], hours[i]) for j in range(len(dates))]
         for i in range(len(hours))],
        index=pivot.index,
        columns=pivot.columns,
    )
    # active 只表示「是否计入统计」：未来和期外都不计入
    active = state.eq(_ST_IN)

    # 总量 / 行均 / 列总 —— 只在 active 单元格上统计
    total_tweets = 0
    row_avg_values = []
    for i in range(len(hours)):
        active_vals = []
        for j in range(len(dates)):
            if active.iloc[i, j]:
                val = int(pivot.iloc[i, j])
                active_vals.append(val)
                total_tweets += val
        row_avg_values.append(
            round(sum(active_vals) / len(active_vals), 1) if active_vals else 0
        )
    row_avg = pd.Series(row_avg_values, index=pivot.index)

    col_total_values = []
    for j in range(len(dates)):
        active_vals = []
        for i in range(len(hours)):
            if active.iloc[i, j]:
                active_vals.append(int(pivot.iloc[i, j]))
        col_total_values.append(sum(active_vals) if active_vals else 0)
    col_total = pd.Series(col_total_values, index=pivot.columns)

    # 逐日趋势：跟前一天比。当天还没过完时趋势没意义，用 '…' 标注
    today_str = now_dt.strftime('%Y-%m-%d')
    col_trend_values = []
    for j, _d in enumerate(dates):
        if j == 0:
            col_trend_values.append('—')
            continue
        cur_v = float(col_total.iloc[j])
        prev_v = float(col_total.iloc[j - 1])
        if _d == today_str:
            col_trend_values.append('…')
        elif prev_v <= 0:
            col_trend_values.append('—')
        elif cur_v > prev_v * 1.1:
            col_trend_values.append('↑')
        elif cur_v < prev_v * 0.9:
            col_trend_values.append('↓')
        else:
            col_trend_values.append('→')

    all_active_values = [
        int(pivot.iloc[i, j])
        for i in range(len(hours))
        for j in range(len(dates))
        if active.iloc[i, j]
    ]
    max_val = max(all_active_values) if all_active_values else 1

    # F4: 平均口径统一——原来用 df['tweet_count'].mean()（全量均值，
    # 含统计期外的行、且不含 pivot 补 0 的空格），与表格的活跃期统计
    # 不一致。统一为活跃口径：活跃总数 / 活跃格数，与 Avg 列、总推文卡同源
    active_count = int(active.values.sum())
    avg_per_hour = total_tweets / active_count if active_count else 0
    peak_hour = df.loc[df['tweet_count'].idxmax()] if not df.empty else None
    days_count = len(df['date'].unique())

    if days_count >= 2:
        dates_sorted = sorted(df['date'].unique())
        latest_total = df[df['date'] == dates_sorted[-1]]['tweet_count'].sum()
        prev_total = df[df['date'] == dates_sorted[-2]]['tweet_count'].sum()
        if latest_total > prev_total * 1.1:
            trend = "↑"
        elif latest_total < prev_total * 0.9:
            trend = "↓"
        else:
            trend = "→"
    else:
        trend = "—"

    return {
        'pivot': pivot,
        'active': active,
        'state': state,
        'hours': hours,
        'dates': dates,
        'row_avg': row_avg,
        'col_total': col_total,
        'col_trend': col_trend_values,
        'total_tweets': total_tweets,
        'max_val': max_val,
        'avg_per_hour': avg_per_hour,
        'peak_hour': peak_hour,
        'days_count': days_count,
        'trend': trend,
        'now_dt': now_dt,
    }


def render_explorer_section():
    """渲染推文探索器 UI"""
    return html.Div([
        html.H4("🔍 推文探索器", style={'marginBottom': 10}),
        html.P("按时间范围或事件筛选，查看推文数量的日期-小时分布",
               style={'color': '#6c757d', 'fontSize': '13px', 'marginTop': 0}),

        html.Div([
            html.Div([
                html.Label("筛选模式:", style={'fontWeight': 'bold', 'marginRight': '10px'}),
                dcc.Dropdown(
                    id='tweet-explorer-mode',
                    options=[
                        {'label': '事件', 'value': 'event'},
                        {'label': '近7天', 'value': '7d'},
                        {'label': '近30天', 'value': '30d'},
                        {'label': '近90天', 'value': '90d'},
                        {'label': '自定义', 'value': 'custom'},
                    ],
                    value='7d',
                    style={'width': '150px', 'display': 'inline-block'}
                ),
            ], style={'display': 'inline-block', 'marginRight': '15px'}),

            html.Div([
                html.Label("事件:", style={'fontWeight': 'bold', 'marginRight': '10px'}),
                dcc.Dropdown(
                    id='tweet-explorer-event',
                    options=[],
                    placeholder='选择事件',
                    style={'width': '350px', 'display': 'inline-block'}
                ),
            ], id='tweet-explorer-event-container', style={'display': 'none'}),

            html.Div([
                html.Label("开始日期:", style={'fontWeight': 'bold', 'marginRight': '10px'}),
                dcc.DatePickerSingle(
                    id='tweet-explorer-start-date',
                    display_format='YYYY-MM-DD',
                    placeholder='选择日期',
                    style={'width': '140px', 'display': 'inline-block', 'marginRight': '15px'}
                ),
                html.Label("结束日期:", style={'fontWeight': 'bold', 'marginRight': '10px'}),
                dcc.DatePickerSingle(
                    id='tweet-explorer-end-date',
                    display_format='YYYY-MM-DD',
                    placeholder='选择日期',
                    style={'width': '140px', 'display': 'inline-block'}
                ),
            ], id='tweet-explorer-date-container', style={'display': 'none'}),
        ], style={
            'padding': '12px 15px',
            'backgroundColor': '#f8f9fa',
            'borderRadius': '6px',
            'marginBottom': '15px',
            'display': 'flex',
            'flexWrap': 'wrap',
            'gap': '10px',
            'alignItems': 'center'
        }),

        html.Div(id='tweet-explorer-stats', style={'marginBottom': '15px'}),
        html.Div(id='tweet-explorer-table', style={'overflowX': 'auto', 'marginTop': '10px'}),
        html.Div([
            html.Strong("📖 如何阅读："),
            html.Span("表格横轴为日期，纵轴为 UTC 小时，绿色深浅表示该时段推文数（越深越多）。"
                      "深灰格 = 该时段不在事件统计期内且已经过去；极淡格 = 时间还没到（未来）。"
                      "橙框 = 当前最新数据所在的小时（随数据更新自动移动）；蓝框 = 事件统计周期的起点。"
                      "Total 行 = 该日期统计期内推文合计（末格为日均）；Avg 列 = 该小时仅统计期内的平均值；"
                      "Trend 行 = 与前一天相比的升降（… 表示当天还没过完，趋势暂不成立）。",
                      style={'color': '#495057', 'fontSize': '12px'}),
            html.Br(),
            html.Strong("💡 统计意义："),
            html.Span("可以快速识别推文高峰时段和日期分布，辅助判断事件的推文密度规律。",
                      style={'color': '#495057', 'fontSize': '12px'})
        ], style={'padding': '8px 12px', 'backgroundColor': '#f1f3f5', 'borderRadius': '4px', 'marginTop': '10px'}),
    ], style={'marginBottom': 20})


# ========== 回调 1：填充事件下拉 ==========

@callback(
    Output('tweet-explorer-event', 'options'),
    Input('series-selector', 'value'),
    Input('url', 'pathname'),
)
def populate_event_dropdown(series, pathname):
    if pathname != '/insights':
        return no_update
    # include_active=True：正在跑的事件也要能选（原来被 SQL 直接过滤掉了）
    events_df = get_event_timeline_events(series, include_active=True)
    if events_df.empty:
        return []
    options = []
    for _, row in events_df.iterrows():
        label = row['slug'].replace('elon-musk-of-tweets-', '')
        if 'is_active' in events_df.columns and bool(row['is_active']):
            label += '（进行中）'
        options.append({'label': label, 'value': row['id']})
    return options


# ========== 回调 2：切换输入区显示 ==========

@callback(
    Output('tweet-explorer-event-container', 'style'),
    Output('tweet-explorer-date-container', 'style'),
    Input('tweet-explorer-mode', 'value')
)
def toggle_explorer_inputs(mode):
    if mode == 'event':
        return {'display': 'inline-block', 'marginRight': '15px'}, {'display': 'none'}
    elif mode == 'custom':
        return {'display': 'none'}, {'display': 'inline-block'}
    else:
        return {'display': 'none'}, {'display': 'none'}


# ========== 回调 3：更新探索器数据（守卫 + 编排 + 渲染） ==========

@callback(
    Output('tweet-explorer-stats', 'children'),
    Output('tweet-explorer-table', 'children'),
    Input('tweet-explorer-mode', 'value'),
    Input('tweet-explorer-event', 'value'),
    Input('tweet-explorer-start-date', 'value'),
    Input('tweet-explorer-end-date', 'value'),
    Input('url', 'pathname'),
)
def update_tweet_explorer(mode, event_id, start_date, end_date, pathname):
    # ---- 守卫 ----
    if pathname != '/insights':
        return no_update, no_update

    today = datetime.now().date()

    if mode == 'event' and not event_id:
        empty_fig = go.Figure()
        empty_fig.add_annotation(
            text="请先选择一个事件",
            showarrow=False,
            font=dict(size=16, color='#6c757d')
        )
        empty_fig.update_layout(
            height=300,
            margin=dict(l=0, r=0, t=0, b=0),
            xaxis=dict(visible=False),
            yaxis=dict(visible=False)
        )
        return html.Div("请选择事件"), dcc.Graph(figure=empty_fig)

    # ---- 编排：折算区间 → 取数 → 计算 ----
    rng = _resolve_range(mode, event_id, start_date, end_date, today)

    df = get_tweet_matrix(rng['start'], rng['end'])
    if df.empty:
        return html.Div("暂无数据"), html.Div("暂无数据")

    stats = _compute_stats(df, rng['stat_start_dt'], rng['stat_end_dt'])

    hours = stats['hours']
    dates = stats['dates']
    pivot = stats['pivot']
    active = stats['active']
    state = stats['state']
    stat_start_dt = rng['stat_start_dt']
    row_avg = stats['row_avg']
    col_total = stats['col_total']
    max_val = stats['max_val']
    total_tweets = stats['total_tweets']
    avg_per_hour = stats['avg_per_hour']
    peak_hour = stats['peak_hour']
    days_count = stats['days_count']
    trend = stats['trend']

    # ---- 最新数据位置（表格高亮用） ----
    # 口径：tweet_hourly 的 MAX 时间戳转 UTC，而不是 datetime.now()。
    # 数据没到时高亮不动，数据一到自动跟到新格，不需要整点对齐。
    latest = get_latest_data_hour()
    cur_date = latest.get('date')
    cur_hour = latest.get('hour')

    # ---- 渲染：事件倒计时（只在「事件」模式下、且事件还没结束时出现） ----
    # 秒级跳动交给 assets/countdown.js 读 data-end-ts，服务端只渲染一次
    countdown_bar = None
    if mode == 'event' and event_id:
        end_ts = get_event_end_ts(event_id)
        if end_ts and end_ts > int(datetime.now(timezone.utc).timestamp()):
            countdown_bar = html.Div([
                html.Span("⏳ 距离事件结束 ", style={'fontWeight': 'bold'}),
                html.Span("--", **{'data-end-ts': str(end_ts)},
                          style={'fontFamily': 'Menlo, Consolas, monospace',
                                 'fontWeight': 'bold', 'color': '#e8590c',
                                 'fontSize': '15px'}),
            ], style={'padding': '8px 12px', 'backgroundColor': '#fff4e6',
                      'border': '1px solid #ffd8a8', 'borderRadius': '6px',
                      'marginBottom': '10px', 'fontSize': '13px', 'color': '#495057'})

    # ---- 渲染：统计卡片 ----
    stats_cards = html.Div([
        html.Div([
            html.Div("📊 总推文", style={'fontSize': '12px', 'color': '#6c757d'}),
            html.Div(f"{int(total_tweets):,}", style={'fontSize': '20px', 'fontWeight': 'bold'})
        ], style={'textAlign': 'center', 'padding': '8px 12px', 'backgroundColor': 'white', 'borderRadius': '6px',
                  'boxShadow': '0 1px 3px rgba(0,0,0,0.1)', 'minWidth': '80px'}),
        html.Div([
            html.Div("📈 活跃期平均/小时", style={'fontSize': '12px', 'color': '#6c757d'}),
            html.Div(f"{avg_per_hour:.1f}", style={'fontSize': '20px', 'fontWeight': 'bold'})
        ], style={'textAlign': 'center', 'padding': '8px 12px', 'backgroundColor': 'white', 'borderRadius': '6px',
                  'boxShadow': '0 1px 3px rgba(0,0,0,0.1)', 'minWidth': '80px'}),
        html.Div([
            html.Div("🔥 峰值小时", style={'fontSize': '12px', 'color': '#6c757d'}),
            html.Div(f"{int(peak_hour['hour']):02d}:00" if peak_hour is not None else "N/A",
                     style={'fontSize': '20px', 'fontWeight': 'bold'})
        ], style={'textAlign': 'center', 'padding': '8px 12px', 'backgroundColor': 'white', 'borderRadius': '6px',
                  'boxShadow': '0 1px 3px rgba(0,0,0,0.1)', 'minWidth': '80px'}),
        html.Div([
            html.Div("📅 天数", style={'fontSize': '12px', 'color': '#6c757d'}),
            html.Div(str(days_count), style={'fontSize': '20px', 'fontWeight': 'bold'})
        ], style={'textAlign': 'center', 'padding': '8px 12px', 'backgroundColor': 'white', 'borderRadius': '6px',
                  'boxShadow': '0 1px 3px rgba(0,0,0,0.1)', 'minWidth': '80px'}),
        html.Div([
            html.Div("📈 趋势", style={'fontSize': '12px', 'color': '#6c757d'}),
            html.Div(trend, style={'fontSize': '20px', 'fontWeight': 'bold', 'color': '#2ecc71' if trend == '↑' else '#e74c3c' if trend == '↓' else '#f39c12'})
        ], style={'textAlign': 'center', 'padding': '8px 12px', 'backgroundColor': 'white', 'borderRadius': '6px',
                  'boxShadow': '0 1px 3px rgba(0,0,0,0.1)', 'minWidth': '80px'}),
    ], style={
        'display': 'flex', 'flexWrap': 'wrap', 'gap': '15px', 'justifyContent': 'space-around'
    })

    # ---- 渲染：矩阵表 ----
    # 用 html.Table 而不是 Plotly Table：Plotly 表格无法给「单个格」描边，
    # 而参考图的橙框（当前小时）和蓝框（事件开始）正是单格边框。
    def _green_cell(val):
        """绿色阶：0 条淡绿 → 峰值深绿；深底自动换白字"""
        if val <= 0:
            return '#f4fbf6', '#868e96'
        t = min(val / max_val, 1.0) if max_val > 0 else 0
        r = int(224 - t * 197)
        g = int(247 - t * 153)
        b = int(231 - t * 199)
        return f'rgb({r},{g},{b})', ('#ffffff' if t > 0.55 else '#1b3a24')

    td_base = {
        'padding': '3px 7px', 'textAlign': 'center', 'fontSize': '11px',
        'border': '1px solid #e9ecef', 'minWidth': '44px',
    }

    start_cell = None
    if stat_start_dt is not None:
        start_cell = (stat_start_dt.strftime('%Y-%m-%d'), int(stat_start_dt.hour))

    # 表头
    head = [html.Th('小时', style={**td_base, 'backgroundColor': '#f1f3f5',
                                   'fontWeight': 'bold', 'color': '#2c3e50'})]
    for _d in dates:
        h_style = {**td_base, 'backgroundColor': '#f1f3f5',
                   'fontWeight': 'bold', 'color': '#2c3e50'}
        if cur_date and _d == cur_date:
            h_style['backgroundColor'] = '#d3f9d8'   # 当前数据所在日：淡绿
        head.append(html.Th(_d, style=h_style))
    head.append(html.Th('AVG', style={**td_base, 'backgroundColor': '#f1f3f5',
                                      'fontWeight': 'bold', 'color': '#2c3e50'}))
    table_rows = [html.Tr(head)]

    # 数据行
    for i, hour_val in enumerate(hours):
        cells = [html.Td(f"{hour_val:02d}",
                         style={**td_base, 'backgroundColor': '#f8f9fa',
                                'color': '#495057', 'fontWeight': 'bold'})]
        for j, _d in enumerate(dates):
            st = state.iloc[i, j]
            val = int(pivot.iloc[i, j])
            style = dict(td_base)
            if st == _ST_FUTURE:
                style.update({'backgroundColor': _COLOR_FUTURE, 'color': '#dee2e6'})
                txt = ''
            elif st == _ST_PAST:
                style.update({'backgroundColor': _COLOR_PAST, 'color': '#868e96'})
                txt = val if val else ''
            else:
                bg, fg = _green_cell(val)
                style.update({'backgroundColor': bg, 'color': fg})
                txt = val

            # 单格描边：当前小时优先于事件开始
            if cur_date is not None and _d == cur_date and int(hour_val) == int(cur_hour):
                style['border'] = _BORDER_NOW
            elif start_cell and _d == start_cell[0] and int(hour_val) == start_cell[1]:
                style['border'] = _BORDER_START
            cells.append(html.Td(txt, style=style))

        cells.append(html.Td(round(row_avg.iloc[i], 1),
                             style={**td_base, 'backgroundColor': '#eef7f1',
                                    'color': '#2b8a3e'}))
        table_rows.append(html.Tr(cells))

    # Total 行
    total_cells = [html.Td('Total', style={**td_base, 'backgroundColor': '#f1f3f5',
                                           'fontWeight': 'bold', 'color': '#2c3e50'})]
    for j in range(len(dates)):
        total_cells.append(html.Td(int(col_total.iloc[j]),
                                   style={**td_base, 'backgroundColor': '#f8f9fa',
                                          'fontWeight': 'bold', 'color': '#2c3e50'}))
    avg_all = (round(total_tweets / len(dates), 1) if dates else 0)
    total_cells.append(html.Td(avg_all, style={**td_base, 'backgroundColor': '#f8f9fa',
                                               'fontWeight': 'bold', 'color': '#2c3e50'}))
    table_rows.append(html.Tr(total_cells))

    # Trend 行（对比前一天；'…' = 当天还没过完，趋势无意义）
    trend_colors = {'↑': '#2b8a3e', '↓': '#c92a2a', '→': '#868e96',
                    '—': '#adb5bd', '…': '#adb5bd'}
    trend_cells = [html.Td('Trend', style={**td_base, 'backgroundColor': '#f1f3f5',
                                           'fontWeight': 'bold', 'color': '#2c3e50'})]
    for mark in stats['col_trend']:
        trend_cells.append(html.Td(mark, style={**td_base, 'backgroundColor': '#f8f9fa',
                                                'color': trend_colors.get(mark, '#868e96'),
                                                'fontWeight': 'bold', 'fontSize': '13px'}))
    trend_cells.append(html.Td('', style={**td_base, 'backgroundColor': '#f8f9fa'}))
    table_rows.append(html.Tr(trend_cells))

    table = html.Table(table_rows,
                       style={'borderCollapse': 'collapse', 'width': '100%'})

    def _swatch(bg, label, border='1px solid #dee2e6'):
        return html.Span([
            html.Span(style={'display': 'inline-block', 'width': '12px', 'height': '12px',
                             'backgroundColor': bg, 'border': border,
                             'borderRadius': '2px', 'marginRight': '4px',
                             'verticalAlign': 'middle'}),
            html.Span(label, style={'marginRight': '14px', 'fontSize': '11px',
                                    'color': '#495057'}),
        ], style={'display': 'inline-block', 'verticalAlign': 'middle'})

    legend = html.Div([
        _swatch('#f4fbf6', '0 条'),
        _swatch('rgb(120,190,140)', '中等'),
        _swatch('rgb(27,94,32)', '峰值'),
        _swatch('white', '当前小时', border=_BORDER_NOW),
        _swatch('white', '事件开始', border=_BORDER_START),
        _swatch(_COLOR_PAST, '统计期外'),
        _swatch(_COLOR_FUTURE, '未来（还没到）'),
    ], style={'marginTop': '8px', 'padding': '6px 8px', 'backgroundColor': '#f8f9fa',
              'borderRadius': '4px', 'border': '1px solid #e9ecef'})

    stats_block = stats_cards if countdown_bar is None else html.Div([countdown_bar, stats_cards])
    return stats_block, html.Div([table, legend])

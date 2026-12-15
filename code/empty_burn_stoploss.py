"""3 档空烧止损：广告日规则的决策部分（节选、脱敏）。

来源：ERP 的空烧日规则（配置默认值 + 每日执行时的判定逻辑），
这里只保留「该不该动作、做哪个动作」的决策，去掉了平台写入、数据库读写和日志。

三档：
  第 1 档  昨日含税花费 >= spend_min 且归因 ROAS < roas_max        -> 抬高 ROAS 目标 +raise_delta
  第 2 档  连续 consecutive_days_to_pause 天命中第 1 档              -> 暂停，次日满足条件后恢复
  第 3 档  近 long_pause_window_days 天含税花费 >= long_pause_spend_min 且 0 单
                                                                   -> 长停，只在每周试投日解冻一天
另有净利保护：连续 profit_pause_days 天「扣广告后净利 < 0」也按暂停处理。
当前默认 raise_only_mode=True：第 2 档和净利保护一律只抬目标、不暂停，
第 3 档（长时间花了钱却 0 单）是唯一的兜底暂停；同一广告 raise_cooldown_days 天内最多抬一次。
"""
from __future__ import annotations

import datetime as dt

DEFAULT_EMPTY_BURN = {
    "spend_min_cny": 10.0,
    "roas_max": 3.0,  # 归因 ROAS 低于此值
    "raise_delta": 1.0,
    "consecutive_days_to_pause": 2,
    "resume_min_pause_days": 1,  # 次日恢复
    "resume_roas_enabled": False,  # 默认不卡近窗 ROAS，可配置开启
    "resume_roas_window_days": 7,
    "resume_roas_min": 3.0,
    "observe_days": 0,  # 0 = 观察期关闭
    "resume_manual_paused": True,  # 人工暂停也次日恢复
    "zero_stock_skip": True,  # 零库存不恢复
    "long_pause_enabled": True,  # 近 7 天含税花费 >= 30 且 0 单 -> 长停
    "long_pause_window_days": 7,
    "long_pause_spend_min_cny": 30.0,
    "long_pause_trial_weekday": 0,  # 周一解冻试投一天
    "profit_pause_enabled": True,  # 连续 2 天扣广告后净利 < 0 -> 暂停，次日恢复复查
    "profit_pause_days": 2,
    "profit_pause_spend_min_cny": 5.0,  # 每天含税花费低于此值不判净利保护（防小额噪声）
    "raise_only_mode": True,  # 连续 2 天 / 长停 / 净利保护 一律只抬目标 +1，不暂停（长停兜底除外）
    "raise_cooldown_days": 7,  # 同一广告 N 天内最多抬一次
    "extreme_pause_enabled": True,  # 唯一兜底暂停：近 long_pause_window_days 天花费达标且 0 单
    "profit_negative_brief": True,  # 每日广告后净利为负的活动写入日报
}


def is_hit(spend_cny, roas, cfg):
    """第 1 档命中：昨日花费达到门槛，且归因 ROAS 低于上限。"""
    return (
        spend_cny is not None
        and float(spend_cny) >= float(cfg["spend_min_cny"])
        and roas is not None
        and float(roas) < float(cfg["roas_max"])
    )


def compute_streak(daily, metric_date, cfg):
    """从指标日往前数，连续命中第 1 档的天数（第 2 档用）。

    daily: {"YYYY-MM-DD": {"spend_cny": float, "roas": float | None}}
    """
    streak = 0
    day = dt.date.fromisoformat(metric_date)
    limit = int(cfg["consecutive_days_to_pause"]) + 14
    for _ in range(limit):
        m = daily.get(day.isoformat())
        if not m or not is_hit(m.get("spend_cny"), m.get("roas"), cfg):
            break
        streak += 1
        day -= dt.timedelta(days=1)
    return streak


def window_metric(daily, metric_date, days):
    """近 days 天（含指标日）的含税花费合计与订单数合计。"""
    end = dt.date.fromisoformat(metric_date)
    spend, orders, seen = 0.0, 0, 0
    for i in range(int(days)):
        m = daily.get((end - dt.timedelta(days=i)).isoformat())
        if not m or m.get("spend_cny") is None:
            continue
        seen += 1
        spend += float(m["spend_cny"])
        orders += int(m.get("orders") or 0)
    return {"spend_cny": spend if seen else None, "orders": orders}


def decide_running(daily, profit_by_day, metric_date, cfg, last_raise_date=None):
    """对一条正在投放的广告做当日决策。

    daily:          按天的广告指标，见 compute_streak
    profit_by_day:  {"YYYY-MM-DD": {"profit_cny": float, "nitems": int, "missing": int}}
                    扣广告前的商品利润；nitems=0 或 missing>0 表示利润数据不全，不判净利保护
    last_raise_date: 该广告最近一次成功抬目标的指标日，用于冷却期
    返回 {"kind": "raise" | "pause" | "long_pause" | "profit_pause" | None, ...}
    """
    metric = daily.get(metric_date) or {}
    if metric.get("spend_cny") is None:
        return {"kind": None, "reason": "no_metric"}
    spend = float(metric["spend_cny"])
    roas = metric.get("roas")
    hit = is_hit(spend, roas, cfg)  # 第 1 档
    streak = compute_streak(daily, metric_date, cfg) if hit else 0

    severe = None
    # 第 3 档：近 N 天花费达到长停门槛且 0 单
    if cfg.get("long_pause_enabled", True):
        w = window_metric(daily, metric_date, cfg.get("long_pause_window_days", 7))
        if (
            w["spend_cny"] is not None
            and float(w["spend_cny"]) >= float(cfg.get("long_pause_spend_min_cny", 30))
            and int(w["orders"] or 0) == 0
        ):
            severe = {
                "kind": "long_pause",
                "note": f"近{cfg.get('long_pause_window_days', 7)}天含税花费{float(w['spend_cny']):.2f}且0单",
            }

    # 净利保护：连续 N 天扣广告（含税）后净利为负
    if severe is None and cfg.get("profit_pause_enabled", True):
        nd = int(cfg.get("profit_pause_days", 2))
        neg = []
        d = dt.date.fromisoformat(metric_date)
        for i in range(nd):
            day = (d - dt.timedelta(days=i)).isoformat()
            m = metric if i == 0 else daily.get(day)
            pf = profit_by_day.get(day) or {}
            if not m or m.get("spend_cny") is None or pf.get("nitems", 0) == 0 or pf.get("missing", 0) > 0:
                neg = None
                break
            net = float(pf["profit_cny"]) - float(m["spend_cny"])
            if float(m["spend_cny"]) < float(cfg.get("profit_pause_spend_min_cny", 5.0)) or net >= 0:
                neg = None
                break
            neg.append(round(net, 2))
        if neg:
            severe = {"kind": "profit_pause", "note": f"连续{nd}天扣广告后净利为负：{neg}"}

    if cfg.get("raise_only_mode", True):
        # 只抬目标、不暂停；唯一兜底 = 第 3 档
        if severe and severe["kind"] == "long_pause" and cfg.get("extreme_pause_enabled", True):
            return {**severe, "streak": 0}
        if severe is not None or hit:
            cd = max(1, int(cfg.get("raise_cooldown_days", 7)))
            if last_raise_date:
                gap = (dt.date.fromisoformat(metric_date) - dt.date.fromisoformat(last_raise_date)).days
                if gap < cd:
                    return {"kind": None, "reason": "raise_cooldown", "streak": streak}
            return {"kind": "raise", "streak": streak, "note": (severe or {}).get("note", "")}
        return {"kind": None, "reason": "miss", "streak": 0}

    # 非「只抬目标」模式：严重档直接暂停；否则第 2 档连续命中暂停，第 1 档抬目标
    if severe is not None:
        return {**severe, "streak": streak}
    if not hit:
        return {"kind": None, "reason": "miss", "streak": 0}
    action = "pause" if streak >= int(cfg["consecutive_days_to_pause"]) else "raise"
    return {"kind": action, "streak": streak}


def decide_paused(state, today, daily, stock_total, stock_positive, cfg, resume_locked=False):
    """对一条被规则暂停（或纳入规则的人工暂停）的广告，判断今天要不要恢复。

    state: {"last_action": str, "paused_at": "YYYY-MM-DD"}
    """
    if resume_locked:
        return {"kind": None, "reason": "resume_locked"}  # 人工设定的暂停锁定期优先
    # 第 3 档长停：只在每周试投日解冻一天
    if state.get("last_action") == "long_pause" and today.weekday() != int(cfg.get("long_pause_trial_weekday", 0)):
        return {"kind": None, "reason": "long_pause_wait"}
    # 零库存不恢复，有货后自动恢复
    if cfg.get("zero_stock_skip", True) and stock_total > 0 and stock_positive == 0:
        return {"kind": None, "reason": "resume_zero_stock"}
    paused_at = state.get("paused_at")
    pause_days = (today - dt.date.fromisoformat(paused_at)).days if paused_at else 0
    win_roas = None
    if cfg.get("resume_roas_enabled"):
        metric_date = (today - dt.timedelta(days=1)).isoformat()
        w = window_metric(daily, metric_date, cfg["resume_roas_window_days"])
        spends = w["spend_cny"]
        win_roas = None if not spends else w.get("roas")
    roas_block = bool(cfg.get("resume_roas_enabled")) and (
        win_roas is None or float(win_roas) < float(cfg["resume_roas_min"])
    )
    if pause_days < int(cfg["resume_min_pause_days"]) or roas_block:
        return {"kind": None, "reason": "resume_wait", "pause_days": pause_days}
    return {"kind": "resume", "pause_days": pause_days}


def raised_target(old_target, cfg):
    """抬目标：旧目标 + raise_delta。"""
    if old_target is None or float(old_target) <= 0:
        return None
    return round(float(old_target) + float(cfg["raise_delta"]), 2)


if __name__ == "__main__":
    cfg = dict(DEFAULT_EMPTY_BURN)
    # 示例：连续两天花费达标且 ROAS 低 -> 只抬目标模式下动作是 raise
    daily = {
        "2026-01-09": {"spend_cny": 12.0, "roas": 1.2, "orders": 1},
        "2026-01-10": {"spend_cny": 15.0, "roas": 0.8, "orders": 1},
    }
    print(decide_running(daily, {}, "2026-01-10", cfg))
    # 示例：近 7 天花费 >= 30 且 0 单 -> 第 3 档长停
    daily = {f"2026-01-{d:02d}": {"spend_cny": 5.0, "roas": 0.0, "orders": 0} for d in range(4, 11)}
    print(decide_running(daily, {}, "2026-01-10", cfg))

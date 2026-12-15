"""C 费率校准（仅 Shopee）：上月已结算未取消订单 escrow → 店铺×费项实际费率。
n<30 保留旧费率；n≥30 一次调到位（不设上限）；固定费按「每单费=费率×货款+固定费」最小二乘一并校准；同月已跑过则跳过（force=True 可重跑）；版本化写 erp_shop_fee_rate_versions。
只改 erp_shop_fee_templates（未结算预估/定价用的费率），不回溯已结算订单。
"""
import datetime as dt, json

FEE_MAP = {  # template_key: escrow columns
    "commission_pct": ("commission_fee",),
    "service_pct": ("service_fee",),
    "transaction_pct": ("seller_transaction_fee", "credit_card_transaction_fee"),
    "campaign_pct": ("campaign_fee",),
    "order_ads_pct": ("ads_fee",),
}
CLAMP_PP = None  # 不设调整上限
OTHER_FIXED = ("service_fixed_fee", "order_processing_fixed_fee", "technical_fixed_fee")
MIN_N = 30


def _month_bounds(month):
    y, m = map(int, month.split("-"))
    s = dt.datetime(y, m, 1, tzinfo=dt.timezone(dt.timedelta(hours=8)))
    e = dt.datetime(y + (m == 12), 1 if m == 12 else m + 1, 1, tzinfo=s.tzinfo)
    return int(s.timestamp()), int(e.timestamp())


def ensure_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS erp_shop_fee_rate_versions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, version TEXT NOT NULL, shop_id TEXT NOT NULL, fee_key TEXT NOT NULL,
        sample_n INTEGER NOT NULL, observed_pct REAL, old_pct REAL, new_pct REAL, carry_pp REAL, action TEXT,
        effective_from TEXT, created_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_fee_ver_shop ON erp_shop_fee_rate_versions(shop_id, fee_key, id)")


def _fit(pts):
    # y = a*x + b；b<=0 视为无固定费，退回纯比例
    n = len(pts)
    if not n: return None, 0.0
    sx = sum(x for x, _ in pts); sy = sum(y for _, y in pts)
    sxx = sum(x * x for x, _ in pts); sxy = sum(x * y for x, y in pts)
    den = n * sxx - sx * sx
    if den > 0:
        a = (n * sxy - sx * sy) / den; b = (sy - a * sx) / n
        if b > 0 and a >= 0:
            return a, b
    return (sy / sx if sx else None), 0.0


def run(db_connect, lock, now_iso, month=None, apply=True, force=False):
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
    if not month:
        last = today.replace(day=1) - dt.timedelta(days=1)
        month = f"{last.year}-{last.month:02d}"
    s, e = _month_bounds(month)
    cols = sorted({c for v in FEE_MAP.values() for c in v})
    sel = ", ".join(f"SUM(ABS(COALESCE(e.{c},0)))" for c in cols)
    with db_connect() as conn:
        if apply and not force:
            ensure_schema(conn)
            if conn.execute("SELECT 1 FROM erp_shop_fee_rate_versions WHERE version LIKE ? LIMIT 1", (month + "@%",)).fetchone():
                return {"month": month, "skipped": "already_ran_this_month"}
        orows = conn.execute("""
            SELECT o.shop_id, COALESCE(e.merchant_subtotal,0), """ + ", ".join(f"ABS(COALESCE(e.{c},0))" for c in cols) + """
            FROM shopee_orders o JOIN shopee_order_escrow e ON e.shop_id=o.shop_id AND e.ordersn=o.ordersn
            WHERE o.create_time>=? AND o.create_time<? AND UPPER(COALESCE(o.order_status,''))='COMPLETED'
              AND e.escrow_amount IS NOT NULL AND COALESCE(e.merchant_subtotal,0)>0""", (s, e)).fetchall()
        tpl = {str(r[0]): r for r in conn.execute(
            "SELECT shop_id, " + ", ".join(FEE_MAP) + ", fixed_fee, " + ", ".join(OTHER_FIXED) + " FROM erp_shop_fee_templates").fetchall()}
    by = {}
    for r in orows:
        by.setdefault(str(r[0]), []).append((float(r[1]), dict(zip(cols, (float(v or 0) for v in r[2:])))))
    version = f"{month}@{now_iso()}"
    out = {"month": month, "version": version, "shops": 0, "applied": 0, "kept_low_n": 0, "clamped": 0, "no_template": 0, "changes": []}
    recs, updates = [], []
    for shop_id, lines in by.items():
        n = len(lines)
        out["shops"] += 1
        t = tpl.get(shop_id)
        if t is None:
            out["no_template"] += 1
            continue
        nk = len(FEE_MAP)
        old = dict(zip(FEE_MAP, t[1:1 + nk]))
        old_fixed = float(t[1 + nk] or 0)
        other_fixed = sum(float(v or 0) for v in t[2 + nk:])
        new_vals = {}
        fixed_total = 0.0
        for k, src in FEE_MAP.items():
            a, b = _fit([(x, sum(f[c] for c in src)) for x, f in lines])
            obs = round(a * 100.0, 4) if a is not None else None
            o = float(old[k] or 0)
            if n < MIN_N or obs is None:
                recs.append((version, shop_id, k, n, obs, o, o, 0.0, "keep_low_n")); out["kept_low_n"] += (k == "commission_pct")
                continue
            fixed_total += b
            act = "applied" if abs(obs - o) > 1e-4 else "unchanged"
            recs.append((version, shop_id, k, n, obs, o, obs, 0.0, act))
            if act == "applied":
                new_vals[k] = obs
                out["changes"].append(f"{shop_id}.{k} {o:.2f}→{obs:.2f}(n={n})")
        if n >= MIN_N:
            fx = max(0.0, fixed_total - other_fixed)
            fx = round(fx, 2) if fx < 100 else round(fx, -2)
            act = "applied" if abs(fx - old_fixed) > 1e-6 else "unchanged"
            recs.append((version, shop_id, "fixed_fee", n, fx, old_fixed, fx, 0.0, act))
            if act == "applied":
                new_vals["fixed_fee"] = fx
                out["changes"].append(f"{shop_id}.fixed_fee {old_fixed:g}→{fx:g}(n={n})")
        if new_vals:
            updates.append((shop_id, new_vals))
    if apply:
        eff = today.isoformat()
        with lock, db_connect() as conn:
            ensure_schema(conn)
            conn.executemany("""INSERT INTO erp_shop_fee_rate_versions(version,shop_id,fee_key,sample_n,observed_pct,old_pct,new_pct,carry_pp,action,effective_from,created_at)
                                VALUES (?,?,?,?,?,?,?,?,?,?,?)""", [(*x, eff, now_iso()) for x in recs])
            for shop_id, nv in updates:
                conn.execute("UPDATE erp_shop_fee_templates SET " + ", ".join(f"{k}=?" for k in nv) + " WHERE shop_id=?",
                             (*nv.values(), shop_id))
            conn.commit()
        out["applied"] = len(updates)
    else:
        out["dry_run_updates"] = len(updates)
    return out

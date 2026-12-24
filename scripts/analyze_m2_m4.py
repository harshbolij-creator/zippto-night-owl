import json
import math
import os
import numpy as np
import pandas as pd

os.makedirs("outputs", exist_ok=True)

delivered = pd.read_parquet("cleaned/orders_delivered_clean.parquet")
refunds = pd.read_parquet("cleaned/orders_refunds.parquet")
m1_log = json.load(open("cleaned/m1_cleaning_log.json", encoding="utf-8"))
cost_sheet = json.load(open("cost_sheet.json", encoding="utf-8"))
stores = pd.read_csv("stores.csv")
rider_costs = pd.read_csv("cost_rider_by_hour.csv")
exp_assign = pd.read_csv("experiment_assignment.csv")

# 1. Normalize timestamps & launch/night flags
ts = pd.to_datetime(delivered["order_ts_ist"])
ts = ts.dt.tz_localize("Asia/Kolkata") if ts.dt.tz is None else ts.dt.tz_convert("Asia/Kolkata")
delivered["order_ts_ist"] = ts
delivered["hour_ist"] = ts.dt.hour
delivered["is_night"] = ts.dt.hour.between(0, 3)
launch_ist = pd.Timestamp("2026-09-28 00:00:00", tz="Asia/Kolkata")
delivered["since_launch"] = ts >= launch_ist
delivered["night_date_ist"] = ts.dt.tz_localize(None).dt.normalize()
delivered["week_ist"] = ts.dt.to_period("W-SUN").astype(str)

# 2. Join rider cost by hour
rc = rider_costs[["hour", "rider_cost_per_order"]].drop_duplicates(subset=["hour"])
delivered = delivered.merge(rc, left_on="hour_ist", right_on="hour", how="left")
delivered["rider_cost_calc"] = pd.to_numeric(delivered["rider_cost_per_order"], errors="coerce").fillna(0.0)

# 3. M2 Unit Economics: Net revenue -> minus rider, packaging, and night store cost
gm_rate = float(cost_sheet.get("gross_margin_on_goods", 0.22))
pkg_cost = float(cost_sheet.get("packaging_cost_per_order", 7.0))
store_night_cost = float(cost_sheet.get("night_store_cost_per_store_per_night_inr", 2300.0))

gmv = pd.to_numeric(delivered["gmv"], errors="coerce").fillna(0.0)
disc = pd.to_numeric(delivered["discount"], errors="coerce").fillna(0.0)
fee = pd.to_numeric(delivered["delivery_fee"], errors="coerce").fillna(0.0)

delivered["net_revenue"] = gm_rate * (gmv - disc) + fee
delivered["margin_before_store"] = delivered["net_revenue"] - delivered["rider_cost_calc"] - pkg_cost

# Night store cost (2,300 INR per night-enabled store-night since launch, including 0-order nights)
night_enabled_mask = stores["night_enabled"].astype(str).str.strip().str.lower().isin({"1", "true", "yes"})
night_stores = stores.loc[night_enabled_mask, "store_id"].dropna().unique()

launch_night = delivered[delivered["since_launch"] & delivered["is_night"]].copy()
night_dates = sorted(launch_night["night_date_ist"].dropna().unique())

grid = pd.MultiIndex.from_product([night_stores, night_dates], names=["store_id", "night_date_ist"]).to_frame(index=False)
night_counts = launch_night.groupby(["store_id", "night_date_ist"]).size().rename("n_orders").reset_index()
grid = grid.merge(night_counts, on=["store_id", "night_date_ist"], how="left")
grid["n_orders"] = grid["n_orders"].fillna(0).astype(int)
grid["alloc_per_order"] = np.where(grid["n_orders"] > 0, store_night_cost / grid["n_orders"].clip(lower=1), 0.0)

launch_night = launch_night.merge(
    grid[["store_id", "night_date_ist", "alloc_per_order"]],
    on=["store_id", "night_date_ist"],
    how="left",
)
launch_night["alloc_per_order"] = launch_night["alloc_per_order"].fillna(0.0)

zero_order_store_nights = int((grid["n_orders"] == 0).sum())
zero_order_cost_total = float(zero_order_store_nights * store_night_cost)
extra_drag_per_night_order = zero_order_cost_total / max(len(launch_night), 1)

delivered["contribution_margin"] = delivered["margin_before_store"]
delivered.loc[launch_night.index, "contribution_margin"] = (
    launch_night["margin_before_store"] - launch_night["alloc_per_order"] - extra_drag_per_night_order
)

delivered["hour_band"] = np.where(
    delivered["is_night"], "00-04 IST (Night)",
    np.where(delivered["hour_ist"].between(4, 5), "04-06 IST",
    np.where(delivered["hour_ist"].between(6, 11), "06-12 IST",
    np.where(delivered["hour_ist"].between(12, 17), "12-18 IST", "18-24 IST")))
)

d_launch = delivered[delivered["since_launch"]].copy()
margin_tbl = (
    d_launch.groupby(["city_clean", "hour_band"], as_index=False)
    .agg(
        orders=("order_id", "count"),
        gmv=("gmv", "sum"),
        net_revenue=("net_revenue", "sum"),
        rider_cost=("rider_cost_calc", "sum"),
        contribution_margin=("contribution_margin", "sum"),
    )
)
margin_tbl["margin_per_order"] = margin_tbl["contribution_margin"] / margin_tbl["orders"].clip(lower=1)
margin_tbl.to_csv("outputs/margin_by_city_hourband.csv", index=False)

# 4. Refunds & Q1-Q12
r_ts = pd.to_datetime(refunds["order_ts_ist"] if "order_ts_ist" in refunds.columns else refunds["created_at"])
r_ts = r_ts.dt.tz_localize("Asia/Kolkata") if r_ts.dt.tz is None else r_ts.dt.tz_convert("Asia/Kolkata")
refunds["is_night"] = r_ts.dt.hour.between(0, 3)
refunds["since_launch"] = r_ts >= launch_ist
r_launch = refunds[refunds["since_launch"]].copy()

ref_city_col = "city_clean" if "city_clean" in r_launch.columns else "city"
ref_gmv_abs = pd.to_numeric(r_launch["gmv"], errors="coerce").abs().fillna(0.0)

gmv_by_city = d_launch.groupby("city_clean")["gmv"].sum()
ref_by_city = ref_gmv_abs.groupby(r_launch[ref_city_col]).sum()
net_gmv_ranked = (gmv_by_city - ref_by_city.reindex(gmv_by_city.index).fillna(0.0)).sort_values(ascending=False)

night_cust_counts = d_launch[d_launch["is_night"]].groupby("customer_id").size()
night_repeat_pct = 100.0 * (night_cust_counts >= 2).mean() if len(night_cust_counts) else 0.0

on_time = pd.to_numeric(d_launch["delivered_minutes"], errors="coerce") <= pd.to_numeric(d_launch["promised_minutes"], errors="coerce")
ontime_by_night = (on_time.groupby(d_launch["is_night"]).mean() * 100.0).to_dict()
aov_by_night = d_launch.groupby("is_night")["gmv"].mean().to_dict()
margin_by_night = d_launch.groupby("is_night")["contribution_margin"].mean().to_dict()
city_night_margin = d_launch[d_launch["is_night"]].groupby("city_clean")["contribution_margin"].mean().sort_values()

ref_night = ref_gmv_abs[r_launch["is_night"]].sum()
ref_day = ref_gmv_abs[~r_launch["is_night"]].sum()
gmv_night = d_launch[d_launch["is_night"]]["gmv"].sum()
gmv_day = d_launch[~d_launch["is_night"]]["gmv"].sum()

# Experiment (Q12 & M4)
exp_map = exp_assign[["customer_id", "experiment_group"]].drop_duplicates(subset=["customer_id"])
night_orders_user = d_launch[d_launch["is_night"]].groupby("customer_id").size().rename("night_orders")
exp_night = exp_map.merge(night_orders_user, on="customer_id", how="left")
exp_night["night_orders"] = exp_night["night_orders"].fillna(0.0)

grp_means = exp_night.groupby("experiment_group")["night_orders"].mean()
free_mean = float(grp_means.get("free_delivery", np.nan))
ctrl_mean = float(grp_means.get("control", np.nan))
lift_pct = 100.0 * (free_mean - ctrl_mean) / ctrl_mean if ctrl_mean else np.nan

q_rows = [
    ("Q1", "Delivered orders after cleaning (16w)", int(len(delivered)), "SELECT COUNT(*) FROM orders_delivered_clean;"),
    ("Q2", "Net GMV by city since launch (ranked)", net_gmv_ranked.round(2).to_dict(), "SUM(gmv) - ABS(SUM(refund_gmv)) GROUP BY city_clean ORDER BY 2 DESC;"),
    ("Q3", "Night order share since launch (%)", round(100.0 * d_launch["is_night"].mean(), 2), "AVG(CASE WHEN is_night THEN 1.0 ELSE 0.0 END)*100;"),
    ("Q4", "AOV night vs day", {str(k): round(float(v), 2) for k, v in aov_by_night.items()}, "AVG(gmv) GROUP BY is_night;"),
    ("Q5", "On-time % night vs day", {str(k): round(float(v), 2) for k, v in ontime_by_night.items()}, "AVG(delivered_minutes <= promised_minutes)*100 GROUP BY is_night;"),
    ("Q6", "Contribution margin/order night vs day", {str(k): round(float(v), 2) for k, v in margin_by_night.items()}, "AVG(contribution_margin) GROUP BY is_night;"),
    ("Q7", "Most negative night margin city", city_night_margin.index[0] if len(city_night_margin) else None, "AVG(contribution_margin) WHERE is_night GROUP BY city_clean ORDER BY 2 ASC LIMIT 1;"),
    ("Q8", "Night repeat rate (% >=2 orders)", round(float(night_repeat_pct), 2), "AVG(CASE WHEN cnt >= 2 THEN 1.0 ELSE 0.0 END)*100;"),
    ("Q9", "Refund rate (% GMV) night vs day", {"night": round(100.0 * ref_night / max(gmv_night, 1), 2), "day": round(100.0 * ref_day / max(gmv_day, 1), 2)}, "refund_gmv / order_gmv * 100 GROUP BY is_night;"),
    ("Q10", "Duplicate order rows removed", m1_log.get("duplicate_rows_removed"), "See m1_cleaning_log.json;"),
    ("Q11", "Raw rows with UTC timestamps", m1_log.get("raw_utc_marker_rows"), "See m1_cleaning_log.json;"),
    ("Q12", "Experiment night orders/user & % lift", {"free_delivery": round(free_mean, 4), "control": round(ctrl_mean, 4), "lift_pct": round(float(lift_pct), 2)}, "AVG(night_orders) GROUP BY experiment_group;"),
]
pd.DataFrame(q_rows, columns=["question", "metric", "answer", "query"]).to_csv("outputs/answers_q1_q12.csv", index=False)

# 5. M4 Experiment checks (SRM, conversion, frequency, AOV, margin, CIs, p-values, weekly novelty)
user_agg = (
    d_launch.groupby("customer_id")
    .agg(
        orders=("order_id", "count"),
        night_orders=("is_night", "sum"),
        gmv=("gmv", "sum"),
        margin=("contribution_margin", "sum"),
    )
)
exp_all = exp_map.merge(user_agg, on="customer_id", how="left").fillna(0.0)
exp_all["converted"] = (exp_all["orders"] > 0).astype(int)
exp_all["aov"] = np.where(exp_all["orders"] > 0, exp_all["gmv"] / exp_all["orders"].clip(lower=1), np.nan)

counts = exp_all["experiment_group"].value_counts()
expected = counts.sum() / 2.0
srm_chi2 = float(((counts - expected) ** 2 / expected).sum()) if len(counts) == 2 else np.nan

def diff_stats(series, grp):
    a = series[grp == "free_delivery"].dropna().to_numpy(dtype=float)
    b = series[grp == "control"].dropna().to_numpy(dtype=float)
    diff = float(a.mean() - b.mean())
    se = math.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b))
    z = diff / se if se > 0 else 0.0
    p = math.erfc(abs(z) / math.sqrt(2.0))
    return {
        "free_mean": float(a.mean()),
        "ctrl_mean": float(b.mean()),
        "diff": diff,
        "ci95_low": diff - 1.96 * se,
        "ci95_high": diff + 1.96 * se,
        "p_value": float(p),
    }

m4_summary = {
    "zero_order_store_nights": zero_order_store_nights,
    "zero_order_cost_total_inr": zero_order_cost_total,
    "srm_counts": counts.to_dict(),
    "srm_chi2_df1": srm_chi2,
    "conversion": diff_stats(exp_all["converted"], exp_all["experiment_group"]),
    "night_frequency": diff_stats(exp_all["night_orders"], exp_all["experiment_group"]),
    "aov_conditional": diff_stats(exp_all["aov"], exp_all["experiment_group"]),
    "margin_per_user": diff_stats(exp_all["margin"], exp_all["experiment_group"]),
}
with open("outputs/m4_experiment_summary.json", "w", encoding="utf-8") as f:
    json.dump(m4_summary, f, indent=2)

weekly = (
    d_launch.merge(exp_map, on="customer_id", how="left")
    .groupby(["week_ist", "experiment_group"], as_index=False)
    .agg(
        orders=("order_id", "count"),
        night_orders=("is_night", "sum"),
        users=("customer_id", "nunique"),
        aov=("gmv", "mean"),
        margin_per_order=("contribution_margin", "mean"),
    )
)
weekly["night_orders_per_user"] = weekly["night_orders"] / weekly["users"].clip(lower=1)
weekly.to_csv("outputs/m4_weekly_novelty.csv", index=False)

print("Done. Wrote outputs/answers_q1_q12.csv, outputs/margin_by_city_hourband.csv, outputs/m4_experiment_summary.json, outputs/m4_weekly_novelty.csv")
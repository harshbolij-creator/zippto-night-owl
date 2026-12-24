import json
import os
import pandas as pd

BASE_DIR = "."
OUT_DIR = os.path.join(BASE_DIR, "cleaned")
os.makedirs(OUT_DIR, exist_ok=True)


def load_table(stem: str) -> pd.DataFrame:
    for ext in (".csv", ".parquet", ""):
        path = os.path.join(BASE_DIR, stem + ext)
        if os.path.exists(path):
            return pd.read_parquet(path) if path.endswith(".parquet") else pd.read_csv(path, low_memory=False)
    raise FileNotFoundError(f"Could not find table for '{stem}' in {BASE_DIR}")


def pick_col(df: pd.DataFrame, candidates: list[str], fallback_keywords: list[str]) -> str | None:
    cols_lower = {c.lower(): c for c in df.columns}
    for cand in candidates:
        if cand.lower() in cols_lower:
            return cols_lower[cand.lower()]
    for c in df.columns:
        cl = c.lower()
        if any(k in cl for k in fallback_keywords):
            return c
    return None


orders = load_table("orders")
log: dict[str, object] = {"orders_raw_rows": int(len(orders))}

ts_col = pick_col(orders, ["order_timestamp", "timestamp", "placed_at", "created_at"], ["time", "ts", "placed", "created"])
id_col = pick_col(orders, ["order_id"], ["order"])
city_col = pick_col(orders, ["city"], ["city"])
status_col = pick_col(orders, ["status", "order_status"], ["status"])

# 1. Raw UTC marker count (Question 11)
if ts_col:
    raw_ts = orders[ts_col].astype(str)
    utc_mask = raw_ts.str.contains(r"Z|\+00:00|UTC", case=False, na=False, regex=True)
    log["raw_utc_marker_rows"] = int(utc_mask.sum())
else:
    raw_ts = pd.Series("", index=orders.index, dtype=str)
    log["raw_utc_marker_rows"] = 0

# 2. Deduplicate orders (Question 10)
before_dup = len(orders)
if id_col:
    orders = orders.sort_values(by=[id_col]).drop_duplicates(subset=[id_col], keep="first")
else:
    orders = orders.drop_duplicates()
log["duplicate_rows_removed"] = int(before_dup - len(orders))

# 3. Remove test orders
before_test = len(orders)
test_mask = pd.Series(False, index=orders.index)
for c in orders.columns:
    cl = c.lower()
    s = orders[c].astype(str)
    if cl in {"is_test", "test_flag"}:
        test_mask |= s.str.lower().isin({"1", "true", "yes"})
    elif any(k in cl for k in ["test", "email", "flag", "type", "channel", "user"]):
        test_mask |= s.str.contains(r"\btest\b|@example|qa_order|internal", case=False, na=False, regex=True)
orders = orders[~test_mask].copy()
log["test_rows_removed"] = int(before_test - len(orders))

# 4. Normalize city spellings
if city_col:
    city_map = {
        "blr": "Bengaluru",
        "bangalore": "Bengaluru",
        "bengaluru": "Bengaluru",
        "bom": "Mumbai",
        "mumbai": "Mumbai",
        "del": "Delhi",
        "new delhi": "Delhi",
        "delhi": "Delhi",
        "ncr": "Delhi",
        "hyd": "Hyderabad",
        "hyderabad": "Hyderabad",
    }
    raw_city = orders[city_col].astype(str).str.strip()
    mapped = raw_city.str.lower().map(city_map)
    log["city_spelling_fixes"] = int((mapped.notna() & (raw_city != mapped)).sum())
    orders["city_clean"] = mapped.fillna(raw_city)

# 5. Convert timestamps to IST (Asia/Kolkata) & flag night window (00:00-03:59 IST)
if ts_col:
    parsed = pd.to_datetime(raw_ts.loc[orders.index], errors="coerce", utc=True)
    ist = parsed.dt.tz_convert("Asia/Kolkata")
    orders["order_ts_ist"] = ist
    orders["is_night"] = ist.dt.hour.between(0, 3)
    launch_ist = pd.Timestamp("2026-09-28 00:00:00", tz="Asia/Kolkata")
    orders["since_launch"] = ist >= launch_ist

# 6. Separate refund/negative rows from delivered orders
amt_cols = [c for c in orders.columns if any(k in c.lower() for k in ["gmv", "refund", "amount", "total"])]
neg_mask = pd.Series(False, index=orders.index)
for c in amt_cols:
    neg_mask |= pd.to_numeric(orders[c], errors="coerce").lt(0).fillna(False)

status_refund = (
    orders[status_col].astype(str).str.lower().str.contains("refund", na=False)
    if status_col
    else pd.Series(False, index=orders.index)
)
refunds = orders[neg_mask | status_refund].copy()
non_refunds = orders.drop(index=refunds.index)

if status_col:
    delivered = non_refunds[non_refunds[status_col].astype(str).str.lower().str.contains("deliver", na=False)].copy()
else:
    delivered = non_refunds.copy()

log["refund_rows_separated"] = int(len(refunds))
log["orders_after_cleaning"] = int(len(non_refunds))
log["delivered_orders_after_cleaning"] = int(len(delivered))

delivered.to_parquet(os.path.join(OUT_DIR, "orders_delivered_clean.parquet"), index=False)
refunds.to_parquet(os.path.join(OUT_DIR, "orders_refunds.parquet"), index=False)
with open(os.path.join(OUT_DIR, "m1_cleaning_log.json"), "w", encoding="utf-8") as f:
    json.dump(log, f, indent=2)

print(json.dumps(log, indent=2))
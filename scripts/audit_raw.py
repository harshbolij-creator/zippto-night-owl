import glob, json, os
import pandas as pd

DATA_DIR = "."  # folder where you extracted the zip
files = sorted(glob.glob(os.path.join(DATA_DIR, "*")))
report = {}

for path in files:
    ext = os.path.splitext(path)[1].lower()
    name = os.path.basename(path)
    if ext == ".csv":
        df = pd.read_csv(path, low_memory=False)
    elif ext == ".parquet":
        df = pd.read_parquet(path)
    else:
        continue

    info = {
        "rows": int(len(df)),
        "columns": list(df.columns),
        "null_counts": {c: int(df[c].isna().sum()) for c in df.columns if df[c].isna().sum() > 0},
        "exact_duplicate_rows": int(df.duplicated().sum()),
    }

    # Order IDs (adjust if column is named differently)
    id_cols = [c for c in df.columns if "order" in c.lower() and "id" in c.lower()]
    for c in id_cols:
        info[f"distinct_{c}"] = int(df[c].nunique(dropna=True))
        info[f"dup_{c}"] = int(df[c].duplicated().sum())

    # City values
    city_cols = [c for c in df.columns if "city" in c.lower()]
    for c in city_cols:
        info[f"value_counts_{c}"] = df[c].astype(str).value_counts(dropna=False).to_dict()

    # Negative GMV / refund rows
    amt_cols = [c for c in df.columns if any(k in c.lower() for k in ["gmv", "refund", "amount", "total", "price"])]
    for c in amt_cols:
        s = pd.to_numeric(df[c], errors="coerce")
        info[f"negative_{c}"] = int((s < 0).sum())
        info[f"zero_{c}"] = int((s == 0).sum())

    # Test flags / emails / orders
    test_hits = {}
    for c in df.select_dtypes(include=["object", "string"]).columns:
        col_l = c.lower()
        if any(k in col_l for k in ["test", "email", "flag", "type", "status", "channel", "user"]):
            mask = df[c].astype(str).str.contains(r"test|qa|demo|internal|mock|@example", case=False, na=False, regex=True)
            cnt = int(mask.sum())
            if cnt > 0:
                test_hits[c] = cnt
    info["suspected_test_rows"] = test_hits

    # Date ranges & timezone markers (UTC vs IST)
    ts_cols = [c for c in df.columns if any(k in c.lower() for k in ["time", "ts", "date", "created", "placed"])]
    ts_summary = {}
    for c in ts_cols:
        raw_s = df[c].astype(str)
        utc_mask = raw_s.str.contains(r"Z|\+00:00|UTC", case=False, na=False, regex=True)
        ist_mask = raw_s.str.contains(r"\+05:30|IST", case=False, na=False, regex=True)
        parsed = pd.to_datetime(df[c], errors="coerce")
        ts_summary[c] = {
            "min": str(parsed.min()),
            "max": str(parsed.max()),
            "utc_marker_rows": int(utc_mask.sum()),
            "ist_marker_rows": int(ist_mask.sum()),
            "unparsed_rows": int(parsed.isna().sum() - df[c].isna().sum()),
        }
    info["timestamps"] = ts_summary

    report[name] = info

with open("audit_before.json", "w") as f:
    json.dump(report, f, indent=2)

for name, info in report.items():
    print(f"=== {name}: {info['rows']} rows ===")
    print("  nulls:", info["null_counts"])
    print("  negatives:", {k: v for k, v in info.items() if k.startswith("negative_")})
    print("  test hits:", info["suspected_test_rows"])
    print("  ts:", info["timestamps"])
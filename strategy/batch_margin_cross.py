from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import MARGIN_DIR, RESEARCH_OUTPUT_DIR, SHAREHOLDER_DIR, TDX_DAILY_DIR
from data_pipeline.tdx_daily_to_parquet import normalize_code
from strategy.margin_cross import SIGNAL_COLUMNS, build_feature_frame, event_returns, load_margin, load_price, load_shareholders


def read_codes(codes: str | None = None, codes_file: Path | None = None, limit: int | None = None) -> list[str]:
    items: list[str] = []
    if codes:
        items.extend(part.strip() for part in codes.split(",") if part.strip())
    if codes_file:
        text = codes_file.read_text(encoding="utf-8-sig")
        for line in text.splitlines():
            item = line.strip()
            if not item or item.startswith("#"):
                continue
            items.append(item.split(",")[0].strip())
    normalized_items: list[str] = []
    for item in items:
        if item.strip().lower() in {"code", "symbol", "ticker"}:
            continue
        try:
            normalized_items.append(normalize_code(item))
        except ValueError:
            continue
    normalized = sorted(set(normalized_items))
    return normalized[:limit] if limit else normalized


def resolve_price_path(code: str, price_dir: Path) -> Path:
    candidates = [
        price_dir / f"stock_{code}.parquet",
        price_dir / f"sh_{code}.parquet",
        price_dir / f"sz_{code}.parquet",
        price_dir / f"etf_{code}.parquet",
        price_dir / f"{code}.parquet",
    ]
    for path in candidates:
        if path.exists():
            return path
    raise FileNotFoundError(f"price file not found for {code}: {candidates}")


def resolve_csv_path(code: str, root: Path, prefixes: list[str]) -> Path | None:
    for prefix in prefixes:
        path = root / f"{prefix}_{code}.csv"
        if path.exists():
            return path
    return None


def analyze_one_code(
    code: str,
    price_dir: Path,
    margin_dir: Path,
    shareholder_dir: Path,
    out_dir: Path,
    window: int,
) -> dict[str, object]:
    price_path = resolve_price_path(code, price_dir)
    margin_path = resolve_csv_path(code, margin_dir, ["margin"])
    holders_path = resolve_csv_path(code, shareholder_dir, ["holders"])
    if margin_path is None:
        raise FileNotFoundError(f"margin file not found for {code} under {margin_dir}")

    price = load_price(price_path)
    margin = load_margin(margin_path)
    holders = load_shareholders(holders_path) if holders_path else None
    features = build_feature_frame(price=price, margin=margin, holders=holders, window=window)

    signal_cols = SIGNAL_COLUMNS if holders is not None else ["cross_up"]
    events_frames: list[pd.DataFrame] = []
    summary_frames: list[pd.DataFrame] = []
    for signal in signal_cols:
        events_i = event_returns(features, signal_col=signal)
        if not events_i.empty:
            events_i.insert(0, "signal_name", signal)
        summary_i = summarize_for_batch(events_i, signal)
        events_frames.append(events_i)
        summary_frames.append(summary_i)

    events = pd.concat(events_frames, ignore_index=True) if events_frames else pd.DataFrame()
    summary = pd.concat(summary_frames, ignore_index=True) if summary_frames else pd.DataFrame()
    summary.insert(0, "code", code)

    code_dir = out_dir / code
    code_dir.mkdir(parents=True, exist_ok=True)
    features_path = code_dir / "features.csv"
    events_path = code_dir / "events.csv"
    summary_path = code_dir / "summary.csv"
    meta_path = code_dir / "meta.json"
    features.to_csv(features_path, index=False, encoding="utf-8")
    events.to_csv(events_path, index=False, encoding="utf-8")
    summary.to_csv(summary_path, index=False, encoding="utf-8")

    meta = {
        "code": code,
        "features_rows": int(len(features)),
        "events_rows": int(len(events)),
        "price_path": str(price_path),
        "margin_path": str(margin_path),
        "holders_path": str(holders_path) if holders_path else "",
        "features_path": str(features_path),
        "events_path": str(events_path),
        "summary_path": str(summary_path),
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def summarize_for_batch(events: pd.DataFrame, signal: str, horizons: tuple[int, ...] = (5, 10, 20, 30)) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for horizon in horizons:
        col = f"ret_{horizon}d"
        returns = pd.to_numeric(events[col], errors="coerce").dropna() if not events.empty and col in events else pd.Series(dtype=float)
        rows.append(
            {
                "signal": signal,
                "horizon": horizon,
                "count": int(len(returns)),
                "win_rate": float((returns > 0).mean()) if len(returns) else float("nan"),
                "mean_ret": float(returns.mean()) if len(returns) else float("nan"),
                "median_ret": float(returns.median()) if len(returns) else float("nan"),
            }
        )
    return pd.DataFrame(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Batch build margin-cross signals for stock-level sensors.")
    parser.add_argument("--codes")
    parser.add_argument("--codes-file", type=Path)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--margin-dir", type=Path, default=MARGIN_DIR)
    parser.add_argument("--shareholder-dir", type=Path, default=SHAREHOLDER_DIR)
    parser.add_argument("--out-dir", type=Path, default=RESEARCH_OUTPUT_DIR / "margin_cross_batch")
    parser.add_argument("--window", type=int, default=60)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    codes = read_codes(args.codes, args.codes_file, args.limit)
    if not codes:
        raise SystemExit("no codes provided")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    summaries: list[pd.DataFrame] = []
    metas: list[dict[str, object]] = []
    missing: list[dict[str, str]] = []
    for code in codes:
        try:
            meta = analyze_one_code(
                code=code,
                price_dir=args.price_dir,
                margin_dir=args.margin_dir,
                shareholder_dir=args.shareholder_dir,
                out_dir=args.out_dir,
                window=args.window,
            )
            metas.append(meta)
            summaries.append(pd.read_csv(Path(meta["summary_path"])))
            print(f"ok code={code} features={meta['features_rows']} events={meta['events_rows']}")
        except Exception as exc:
            missing.append({"code": code, "error": str(exc)})
            print(f"missing code={code} error={exc}")

    batch_summary = pd.concat(summaries, ignore_index=True) if summaries else pd.DataFrame()
    batch_summary.to_csv(args.out_dir / "batch_summary.csv", index=False, encoding="utf-8")
    pd.DataFrame(metas).to_csv(args.out_dir / "batch_meta.csv", index=False, encoding="utf-8")
    pd.DataFrame(missing, columns=["code", "error"]).to_csv(
        args.out_dir / "batch_missing.csv", index=False, encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "codes": len(codes),
                "loaded": len(metas),
                "missing": len(missing),
                "out_dir": str(args.out_dir),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

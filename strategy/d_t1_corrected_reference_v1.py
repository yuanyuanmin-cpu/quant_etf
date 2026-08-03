from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.paths import RESEARCH_OUTPUT_DIR, TDX_DAILY_DIR
from strategy.etf_momentum_rotation import (
    ALL_ETFS,
    COST_ONE_WAY,
    INITIAL_CAPITAL,
    MOMENTUM_WINDOW,
    load_price_panel,
    resolve_price_file,
)
from strategy.etf_momentum_rule_c import run_variant_c


BASELINE_ID = "D100 RuleC_clean @ 2026-06-09 / T1-corrected-v1"
START_DATE = "2015-01-01"
END_DATE = "2026-06-09"
OUTPUT_DIR = RESEARCH_OUTPUT_DIR / "d100_rulec_clean_baseline_20260609_t1_corrected_v1"
REFERENCE_NAV_FILE = "d100_rulec_clean_reference_nav_20260609.csv"
REFERENCE_TRADES_FILE = "d100_rulec_clean_reference_trades_20260609.csv"
SUMMARY_FILE = "summary.json"
PROVENANCE_FILE = "provenance.json"
OVERHEAT_CHECK_ETFS_CLEAN = {"510300", "510500", "159915"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate the immutable T1-corrected D100 RuleC_clean reference.")
    parser.add_argument("--price-dir", type=Path, default=TDX_DAILY_DIR)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--start-date", default=START_DATE)
    parser.add_argument("--end-date", default=END_DATE)
    parser.add_argument("--momentum-window", type=int, default=MOMENTUM_WINDOW)
    parser.add_argument("--cost-one-way", type=float, default=COST_ONE_WAY)
    parser.add_argument("--initial-capital", type=float, default=INITIAL_CAPITAL)
    return parser.parse_args()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_value(*args: str) -> str:
    result = subprocess.run(
        ["git", "-c", f"safe.directory={PROJECT_ROOT}", *args],
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def ensure_new_output(output_dir: Path) -> None:
    reserved = [REFERENCE_NAV_FILE, REFERENCE_TRADES_FILE, SUMMARY_FILE, PROVENANCE_FILE]
    existing = [name for name in reserved if (output_dir / name).exists()]
    if existing:
        raise FileExistsError(f"immutable reference already exists in {output_dir}: {existing}")
    output_dir.mkdir(parents=True, exist_ok=True)


def main() -> None:
    args = parse_args()
    output_dir = args.output_dir.resolve()
    ensure_new_output(output_dir)

    git_commit = git_value("rev-parse", "HEAD")
    git_tree_clean = not bool(git_value("status", "--porcelain"))
    if not git_tree_clean:
        raise RuntimeError("reference generation requires a clean git worktree")

    start = pd.Timestamp(args.start_date)
    end = pd.Timestamp(args.end_date)
    open_panel, close_panel = load_price_panel(args.price_dir, start, end)
    nav, trades, _annual, summary, _overheat, _legs = run_variant_c(
        open_panel=open_panel,
        close_panel=close_panel,
        start=start,
        end=end,
        momentum_window=args.momentum_window,
        cost_one_way=args.cost_one_way,
        initial_capital=args.initial_capital,
        overheat_check_etfs=OVERHEAT_CHECK_ETFS_CLEAN,
    )

    nav_path = output_dir / REFERENCE_NAV_FILE
    trades_path = output_dir / REFERENCE_TRADES_FILE
    summary_path = output_dir / SUMMARY_FILE
    provenance_path = output_dir / PROVENANCE_FILE
    nav.to_csv(nav_path, index=False, encoding="utf-8")
    trades.to_csv(trades_path, index=False, encoding="utf-8")

    summary_payload = {
        "baseline_id": BASELINE_ID,
        "annual_ret": summary["annual_ret"],
        "MDD": summary["MDD"],
        "sharpe": summary["sharpe"],
        "calmar": summary["calmar"],
        "n_total_trades": summary["n_total_trades"],
        "start_date": summary["start_date"],
        "end_date": summary["end_date"],
    }
    summary_path.write_text(json.dumps(summary_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    data_files = {code: resolve_price_file(args.price_dir, code) for code in ALL_ETFS}
    provenance = {
        "baseline_id": BASELINE_ID,
        "generated_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "git_commit": git_commit,
        "git_tree_clean": git_tree_clean,
        "command": [sys.executable, *sys.argv],
        "parameters": {
            "start_date": args.start_date,
            "end_date": args.end_date,
            "momentum_window": args.momentum_window,
            "cost_one_way": args.cost_one_way,
            "initial_capital": args.initial_capital,
            "overheat_check_etfs": sorted(OVERHEAT_CHECK_ETFS_CLEAN),
        },
        "data_files": {
            code: {"path": str(path), "sha256": sha256_file(path)} for code, path in data_files.items()
        },
        "outputs": {
            REFERENCE_NAV_FILE: sha256_file(nav_path),
            REFERENCE_TRADES_FILE: sha256_file(trades_path),
            SUMMARY_FILE: sha256_file(summary_path),
        },
    }
    provenance_path.write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(summary_payload, ensure_ascii=False, indent=2))
    print(f"output_dir={output_dir}")


if __name__ == "__main__":
    main()

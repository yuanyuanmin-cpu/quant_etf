from __future__ import annotations

import os
from pathlib import Path


def first_existing(candidates: list[Path], fallback: Path) -> Path:
    for path in candidates:
        if path.exists():
            return path
    return fallback


def env_path(name: str, default: Path) -> Path:
    value = os.environ.get(name)
    return Path(value) if value else default


DEFAULT_TDX_ROOT = env_path(
    "QUANT_ETF_TDX_ROOT",
    first_existing(
        [
            Path("/mnt/d/new_tdx/vipdoc"),
            Path("/home/jovyan/work/new_tdx/vipdoc"),
        ],
        Path("/mnt/d/new_tdx/vipdoc"),
    ),
)

DATA_ROOT = env_path(
    "QUANT_ETF_DATA_ROOT",
    first_existing(
        [
            Path("/home/jovyan/data"),
            Path("/mnt/d/Quant/data"),
        ],
        Path("/mnt/d/Quant/data"),
    ),
)

RAW_DATA_DIR = DATA_ROOT / "raw"
PROCESSED_DATA_DIR = DATA_ROOT / "processed"
CACHE_DIR = DATA_ROOT / "cache"

TDX_DAILY_DIR = PROCESSED_DATA_DIR / "tdx_daily"
MARGIN_DIR = PROCESSED_DATA_DIR / "margin"
ETF_MARGIN_DIR = PROCESSED_DATA_DIR / "etf_margin"
SHAREHOLDER_DIR = PROCESSED_DATA_DIR / "shareholder"
METADATA_DIR = PROCESSED_DATA_DIR / "metadata"
RESEARCH_OUTPUT_DIR = DATA_ROOT / "research_outputs" / "quant_etf"

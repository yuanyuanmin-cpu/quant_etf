# Docker Runbook

Use the existing Docker/Jupyter runtime as the authoritative research environment.

## Runtime

| Item | Value |
|---|---|
| Jupyter Lab | `http://127.0.0.1:8888/lab` |
| Container | `quant_jupyter` |
| Code mount | `/home/jovyan/work/quant_etf` |
| Data mount | `/home/jovyan/data` |
| TDX mount | `/mnt/d/new_tdx:ro` |

Do not write generated data into `/home/jovyan/work/quant_etf`.

## TDX Export

```bash
cd /home/jovyan/work/quant_etf
python data_pipeline/tdx_daily_to_parquet.py \
  --codes 510300,518880,511260 \
  --filename-style market_code
```

Output:

`/home/jovyan/data/processed/tdx_daily`

## SB1 Replay

```bash
cd /home/jovyan/work/quant_etf
python backtest/static_benchmark.py \
  --start-date 2022-01-01 \
  --end-date 2026-05-28 \
  --out-csv /home/jovyan/data/research_outputs/quant_etf/sb1_path_2022_2026_cost23bps.csv \
  --out-summary-json /home/jovyan/data/research_outputs/quant_etf/sb1_summary_2022_2026_cost23bps.json
```

## Selected-100 Margin-Cross Batch

The old `lrye` data is outside the default Jupyter container mount. Use a one-off container with a read-only mount:

```bash
docker run --rm \
  -v /home/yuan/quant_projects:/home/jovyan/work \
  -v /mnt/d/Quant/data:/home/jovyan/data \
  -v /mnt/d/doing/lianghua/lrye:/tmp/lrye:ro \
  docker-jupyter bash -lc "\
    cd /home/jovyan/work/quant_etf && \
    python strategy/batch_margin_cross.py \
      --codes-file /tmp/lrye/data/selected_100_stocks.csv \
      --price-dir /tmp/lrye/data/prices \
      --margin-dir /tmp/lrye/data \
      --shareholder-dir /tmp/lrye/data \
      --out-dir /home/jovyan/data/research_outputs/quant_etf/margin_cross_100_lrye"
```

## Industry Metadata

Preferred:

```bash
cd /home/jovyan/work/quant_etf
python data_pipeline/fetch_stock_metadata.py \
  --codes-file /path/to/selected_100_stocks.csv \
  --method board
```

Fallback for selected-100:

```bash
cd /home/jovyan/work/quant_etf
python data_pipeline/fetch_stock_metadata.py \
  --codes-file /path/to/selected_100_stocks.csv \
  --method individual
```

Output:

`/home/jovyan/data/processed/metadata/stock_industry_current_em.csv`

## Industry Breadth

```bash
cd /home/jovyan/work/quant_etf
python strategy/industry_breadth.py \
  --batch-dir /home/jovyan/data/research_outputs/quant_etf/margin_cross_100_lrye \
  --metadata /home/jovyan/data/processed/metadata/stock_industry_current_em.csv \
  --industry-col industry \
  --signal final_signal \
  --min-valid-count 3
```

## BBI-DEMA Gate Smoke

```bash
cd /home/jovyan/work/quant_etf
python strategy/bbi_dema_gate.py \
  --codes 510300,518880,511260 \
  --out-dir /home/jovyan/data/research_outputs/quant_etf/bbi_dema_gate_smoke
```

This output is a gate diagnostic. It is not a replacement for SB1 core rules.

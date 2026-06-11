# D Shadow Run Operator State Workflow V1

Created: 2026-06-10

This document defines the operator-state governance layer for `D100 RuleC_clean` shadow run. It only governs execution audit and operator workflow. It does not expand the ETF pool, add risk controls, or change the 20-day momentum window.

## Authority Boundary

`operator_state.json` is the formal account-state input. A normal shadow run reads it but never overwrites it.

For no-trade days, the script may write `suggested_operator_state_YYYY-MM-DD.json`. The operator must explicitly promote that suggestion:

```bash
python3 strategy/d_shadow_run_v1.py --accept-state YYYY-MM-DD
```

For the first official state, the operator may initialize from a genesis suggestion:

```bash
python3 strategy/d_shadow_run_v1.py --init-state YYYY-MM-DD
```

`--accept-state` only works when all auto-inherit conditions are true. `--init-state` only works when no existing `operator_state.json` or `operator_state_history.jsonl` exists and the suggestion has `previous_state_hash = "genesis"`.

## State Dates

`valid_for_shadow_date` is checked by exact equality:

```text
operator_state.valid_for_shadow_date == market_data_date
```

If it does not match, the run is `WARN`, `pass_streak = 0`, and production action is forbidden.

For an input `operator_state.json`, `valid_for_pre_open_date` is also checked by exact equality against the same `market_data_date`. It records the pre-open session that this state was valid for before the close being audited.

For newly generated `pre_open_plan_YYYY-MM-DD.json` and `suggested_operator_state_YYYY-MM-DD.json`, `valid_for_pre_open_date` is set to the next planned trading date. Input-state validation and output-state generation therefore use different dates by design.

## Hash And History

State hash is canonical JSON SHA256:

```python
json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
```

All `state_hash` fields are excluded recursively before hashing, so `change_log` can keep a state-hash snapshot without creating a circular hash.

`state_hash` in each `change_log` entry records the version hash of the final accepted `operator_state` this entry belongs to, not the hash of the state at the moment the entry was first written. This value is updated when `--accept-state` recomputes the canonical hash.

The first state uses:

```json
"previous_state_hash": "genesis"
```

Every promotion appends `operator_state_history.jsonl`. `operator_state.json` keeps only the latest 5 `change_log` entries; full history is in JSONL.

After `--accept-state` or `--init-state` succeeds, the source suggestion file receives an `_accepted_as` block containing `accepted_at`, `operator_state_version`, `operator_state_hash`, `operator_state_path`, and `history_event`. The suggestion hash can differ from the final state hash because promotion updates formal state metadata before writing `operator_state.json`.

## Pass Streak

`pass_streak` is derived from history and the current run. It is not stored as a formal field in `operator_state.json`.

Any reset event sets `pass_streak = 0`:

- bootstrap
- `shadow_status` not `PASS`
- `action_required = true`
- `pending_order_after != null`
- manual override
- state mismatch
- hash/history validation failure

`pending_order_after != null` means any pending order exists, not only a failed or deferred pending order.

## Approval

Manual approval uses `valid_until_date`. It is valid only when:

```text
market_data_date <= manual_approval.valid_until_date
```

Any reset event invalidates approval immediately. Approval is still insufficient unless `pass_streak >= 3`.

## Pending And Pre-Open Plan

`pre_open_plan_YYYY-MM-DD.json` is the operator checklist for the next planned session.

If a pending order is not executed:

- `resolution = defer_to_next_day` keeps the pending open and increments `pending_deferred_count`
- `resolution = override_hold` or `manual_decision` ends the pending path and resets streak
- `pending_deferred_count >= 2` sets `pending_max_defer_alert = true`

## Slippage

Current slippage audit uses:

```text
planned_price_basis = signal_trigger_close
slippage_vs_plan_bps = (actual_filled_price / planned_price - 1) * 10000
```

The alert threshold is fixed at `5bps`. Slippage is an execution-audit field only and does not change strategy parameters or cost assumptions.

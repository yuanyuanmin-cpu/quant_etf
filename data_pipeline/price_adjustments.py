from __future__ import annotations

import re
from dataclasses import dataclass

import pandas as pd


PRICE_COLUMNS = ["open", "high", "low", "close"]


@dataclass(frozen=True)
class PriceAdjustment:
    code: str
    resume_date: str
    split_ratio: float
    source: str
    note: str
    jump_threshold: float = 0.30

    @property
    def back_adjust_factor(self) -> float:
        return 1.0 / self.split_ratio


OFFICIAL_PRICE_ADJUSTMENTS = {
    "510500": [
        PriceAdjustment(
            code="510500",
            resume_date="2015-04-15",
            split_ratio=0.28032483,
            source="https://www.sse.com.cn/disclosure/fund/announcement/c/2015-04-15/510500_20150415_2.pdf",
            note="SSE-published 2015 fund-share conversion result for 510500.",
        )
    ]
}


def normalize_code(value: str) -> str:
    text = str(value).strip()
    match = re.search(r"(\d{6})", text)
    if match:
        return match.group(1)
    digits = re.sub(r"\D", "", text)
    if not digits:
        raise ValueError(f"invalid code: {value}")
    return digits[-6:].zfill(6)


def apply_price_adjustments(data: pd.DataFrame, code: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    normalized = normalize_code(code)
    events = OFFICIAL_PRICE_ADJUSTMENTS.get(normalized, [])
    if not events:
        return data.copy(), pd.DataFrame(columns=adjustment_log_columns())

    frame = data.copy()
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame = frame.sort_values("date").reset_index(drop=True)

    rows: list[dict[str, object]] = []
    for event in events:
        resume_date = pd.Timestamp(event.resume_date)
        matches = frame.index[frame["date"] == resume_date].tolist()
        if not matches:
            rows.append(log_row(event, status="missing_resume_date"))
            continue
        loc = int(matches[0])
        if loc <= 0:
            rows.append(log_row(event, status="missing_previous_trade_date"))
            continue

        prev_loc = loc - 1
        prev_date = pd.Timestamp(frame.loc[prev_loc, "date"])
        prev_close = float(frame.loc[prev_loc, "close"])
        resume_close = float(frame.loc[loc, "close"])
        raw_jump_ret = resume_close / prev_close - 1.0 if prev_close > 0 else float("nan")

        if abs(raw_jump_ret) <= event.jump_threshold:
            rows.append(
                log_row(
                    event,
                    status="skipped_no_large_jump",
                    prev_trade_date=prev_date,
                    prev_close_before_adjust=prev_close,
                    close_at_resume=resume_close,
                    raw_jump_ret=raw_jump_ret,
                    jump_ret_after_adjust=raw_jump_ret,
                )
            )
            continue

        factor = event.back_adjust_factor
        mask = frame["date"] < resume_date
        frame.loc[mask, PRICE_COLUMNS] = frame.loc[mask, PRICE_COLUMNS].astype("float64") * factor
        adjusted_prev_close = float(frame.loc[prev_loc, "close"])
        jump_ret_after_adjust = resume_close / adjusted_prev_close - 1.0 if adjusted_prev_close > 0 else float("nan")
        rows.append(
            log_row(
                event,
                status="applied",
                prev_trade_date=prev_date,
                prev_close_before_adjust=prev_close,
                close_at_resume=resume_close,
                raw_jump_ret=raw_jump_ret,
                jump_ret_after_adjust=jump_ret_after_adjust,
            )
        )

    return frame, pd.DataFrame(rows, columns=adjustment_log_columns())


def adjustment_log_columns() -> list[str]:
    return [
        "code",
        "resume_date",
        "prev_trade_date",
        "status",
        "split_ratio",
        "back_adjust_factor",
        "prev_close_before_adjust",
        "close_at_resume",
        "raw_jump_ret",
        "jump_ret_after_adjust",
        "source",
        "note",
    ]


def log_row(
    event: PriceAdjustment,
    status: str,
    prev_trade_date: pd.Timestamp | None = None,
    prev_close_before_adjust: float | None = None,
    close_at_resume: float | None = None,
    raw_jump_ret: float | None = None,
    jump_ret_after_adjust: float | None = None,
) -> dict[str, object]:
    return {
        "code": event.code,
        "resume_date": event.resume_date,
        "prev_trade_date": "" if prev_trade_date is None else prev_trade_date.date().isoformat(),
        "status": status,
        "split_ratio": event.split_ratio,
        "back_adjust_factor": event.back_adjust_factor,
        "prev_close_before_adjust": prev_close_before_adjust,
        "close_at_resume": close_at_resume,
        "raw_jump_ret": raw_jump_ret,
        "jump_ret_after_adjust": jump_ret_after_adjust,
        "source": event.source,
        "note": event.note,
    }

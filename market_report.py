#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import hashlib
import plistlib
import re
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

import akshare as ak
import pandas as pd
import requests
from bs4 import BeautifulSoup
from dateutil.relativedelta import relativedelta
from PIL import Image, ImageDraw, ImageFont


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = BASE_DIR / "reports"
LOGS_DIR = BASE_DIR / "logs"
VERSION_FILE = BASE_DIR / "VERSION"
LAUNCHD_LABEL = "com.codex.market-daily-report"
LAUNCHD_PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
EXPECTED_REPORT_HOUR = 9
EXPECTED_REPORT_MINUTE = 0
QDII_PREMIUM_MISMATCH_THRESHOLD = 2.0


def read_project_version() -> str:
    try:
        return VERSION_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"


PROJECT_VERSION = read_project_version()

SMM_URL = "https://hq.smm.cn/h5/Li2CO3"
SMM_NEW_ENERGY_URL = "https://newenergy.smm.cn/price/14042-15010-0"
SMM_PRODUCT_ID = "201102250059"
SMM_CACHE = DATA_DIR / "smm_battery_lithium_carbonate.csv"
SMM_NEW_ENERGY_PRODUCTS = [
    {
        "product_id": "202304170001",
        "name": "SMM锂辉石原矿(CIF中国)(周) 1.2%低值(人民币)",
        "fallback_unit": "元/吨",
        "price_field": "low",
        "convert_usd_to_cny": True,
    },
    {
        "product_id": "202309260001",
        "name": "SMM锂辉石(中国现货) 5%低值",
        "fallback_unit": "元/吨",
        "price_field": "low",
        "convert_usd_to_cny": False,
    },
]
CARD_STYLE_VERSION = "cn-red-up-v1"
IMAGE_STYLE_VERSION = "market-image-cn-red-up-v1"
IMAGE_PERIODS = [
    ("1日", "1日"),
    ("7日", "7日"),
    ("30日", "30日"),
    ("3月", "3个月"),
    ("6月", "半年"),
    ("1年", "1年"),
]
US_STOCK_NAMES = {
    "QQQ",
    "QQQM",
    "标普500ETF SPY",
    "标普500ETF VOO",
    "英伟达 NVDA",
    "苹果 AAPL",
    "谷歌 GOOGL",
    "SpaceX SPCX",
}
US_SP500_NAMES = {"标普500ETF SPY", "标普500ETF VOO"}
US_NASDAQ_NAMES = {"QQQ", "QQQM"}
US_MARKET_CAP_SYMBOLS = {
    "QQQ": "QQQ",
    "QQQM": "QQQM",
    "SPY": "SPY",
    "VOO": "VOO",
    "NVDA": "NVDA",
    "AAPL": "AAPL",
    "GOOGL": "GOOGL",
    "SPCX": "SPCX",
}
US_MARKET_PREFIXES = ("105", "106", "107")
GOLD_FUND_ASSETS: list[tuple[str, str]] = [
    ("000216", "华安黄金ETF联接A 000216"),
]
QDII_ETF_ASSETS: list[tuple[str, str]] = [
    ("513110", "纳指ETF华泰柏瑞 513110"),
    ("159696", "纳指ETF易方达 159696"),
    ("159501", "纳指ETF嘉实 159501"),
    ("159660", "纳指ETF汇添富 159660"),
    ("513870", "纳指ETF富国 513870"),
    ("159941", "纳指ETF广发 159941"),
    ("513100", "纳指ETF国泰 513100"),
    ("159655", "标普500ETF华夏 159655"),
    ("159612", "标普500ETF国泰 159612"),
    ("513500", "标普500ETF博时 513500"),
    ("513650", "标普500ETF南方 513650"),
]
QDII_OPEN_FUND_ASSETS: list[tuple[str, str]] = [
    ("013402", "华夏恒生科技ETF发起式联接(QDII)A 013402"),
    ("024247", "工银港股红利ETF联接A 024247"),
]
QDII_ASSETS = QDII_ETF_ASSETS + QDII_OPEN_FUND_ASSETS
QDII_NAMES = {name for _, name in QDII_ASSETS}
QDII_SYMBOLS = {symbol for symbol, _ in QDII_ASSETS}
QDII_ETF_SYMBOLS = {symbol for symbol, _ in QDII_ETF_ASSETS}
QDII_SP500_SYMBOLS = {"159655", "159612", "513500", "513650"}
QDII_HK_SYMBOLS = {symbol for symbol, _ in QDII_OPEN_FUND_ASSETS}
QDII_NASDAQ_SYMBOLS = QDII_ETF_SYMBOLS - QDII_SP500_SYMBOLS

PERIODS: list[tuple[str, relativedelta]] = [
    ("1日", relativedelta(days=1)),
    ("7日", relativedelta(days=7)),
    ("15日", relativedelta(days=15)),
    ("30日", relativedelta(days=30)),
    ("3个月", relativedelta(months=3)),
    ("半年", relativedelta(months=6)),
    ("1年", relativedelta(years=1)),
]


@dataclass
class AssetResult:
    name: str
    date: str
    price: float | None
    unit: str
    source: str
    changes: dict[str, float | None]
    note: str = ""
    market_cap: float | None = None
    market_cap_currency: str = ""
    extra_label: str = ""
    extra_value: float | None = None
    extra_changes: dict[str, float | None] = field(default_factory=dict)
    quality_warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ReportSubsection:
    name: str
    predicate: Callable[[AssetResult], bool]


@dataclass(frozen=True)
class ReportGroup:
    name: str
    predicate: Callable[[AssetResult], bool]
    subsections: tuple[ReportSubsection, ...] = ()


@dataclass(frozen=True)
class DataQualityIssue:
    asset: str
    severity: str
    code: str
    message: str


@dataclass(frozen=True)
class DeliveryResult:
    channel: str
    configured: bool
    ok: bool
    required: bool = False
    message: str = ""
    error: str = ""
    message_id: str = ""


@dataclass(frozen=True)
class HealthCheckResult:
    ok: bool
    messages: list[str]


def ensure_dirs() -> None:
    for directory in (DATA_DIR, REPORTS_DIR, LOGS_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def parse_asset_date(value: str) -> pd.Timestamp | None:
    try:
        timestamp = pd.to_datetime(value, errors="coerce")
    except Exception:
        return None
    if pd.isna(timestamp):
        return None
    return pd.Timestamp(timestamp).tz_localize(None).normalize()


def freshness_limit_days(result: AssetResult) -> int:
    if "(周)" in result.name or "周)" in result.name:
        return 14
    if result.source == "SMM" or result.name.startswith("SMM"):
        return 7
    return 5


def should_expect_market_cap(result: AssetResult) -> bool:
    if not result.market_cap_currency:
        return False
    if result.name in US_SP500_NAMES or result.name in US_NASDAQ_NAMES:
        return False
    return True


def extreme_change_threshold(label: str) -> float:
    thresholds = {
        "1日": 15.0,
        "7日": 20.0,
        "15日": 25.0,
        "30日": 35.0,
        "3个月": 50.0,
        "半年": 75.0,
        "1年": 100.0,
    }
    return thresholds.get(label, 20.0)


def assess_data_quality(
    results: list[AssetResult],
    as_of: pd.Timestamp | datetime | None = None,
) -> list[DataQualityIssue]:
    reference_date = pd.Timestamp(as_of or datetime.now()).tz_localize(None).normalize()
    issues: list[DataQualityIssue] = []

    for result in results:
        asset_date = parse_asset_date(result.date)
        if result.price is None:
            issues.append(
                DataQualityIssue(
                    asset=result.name,
                    severity="error",
                    code="missing_price",
                    message=f"{result.name} 缺少最新价。",
                )
            )
        if asset_date is None:
            issues.append(
                DataQualityIssue(
                    asset=result.name,
                    severity="error",
                    code="missing_date",
                    message=f"{result.name} 缺少有效数据日期。",
                )
            )
        else:
            age_days = int((reference_date - asset_date).days)
            limit_days = freshness_limit_days(result)
            if age_days > limit_days:
                issues.append(
                    DataQualityIssue(
                        asset=result.name,
                        severity="warning",
                        code="stale_data",
                        message=f"{result.name} 数据可能过旧：{result.date}，距今 {age_days} 天。",
                    )
                )

        if should_expect_market_cap(result) and result.market_cap is None:
            issues.append(
                DataQualityIssue(
                    asset=result.name,
                    severity="warning",
                    code="missing_market_cap",
                    message=f"{result.name} 缺少总市值。",
                )
            )

        if "使用本地缓存" in result.note or "改用本地每日缓存" in result.note:
            issues.append(
                DataQualityIssue(
                    asset=result.name,
                    severity="warning",
                    code="cache_fallback",
                    message=f"{result.name} 使用本地缓存数据。",
                )
            )

        for label, change in result.changes.items():
            if change is not None and abs(change) >= extreme_change_threshold(label):
                issues.append(
                    DataQualityIssue(
                        asset=result.name,
                        severity="warning",
                        code="extreme_change",
                        message=f"{result.name} {label} 涨跌幅异常：{format_change(change)}。",
                    )
                )

        for warning in result.quality_warnings:
            issues.append(
                DataQualityIssue(
                    asset=result.name,
                    severity="warning",
                    code="quality_warning",
                    message=f"{result.name} {warning}",
                )
            )

    return issues


def format_quality_summary(issues: list[DataQualityIssue], limit: int = 8) -> list[str]:
    if not issues:
        return []

    lines = ["", "## 数据质量摘要"]
    for issue in issues[:limit]:
        level = "错误" if issue.severity == "error" else "警告"
        lines.append(f"- [{level}] {issue.message}")
    remaining = len(issues) - limit
    if remaining > 0:
        lines.append(f"- 另有 {remaining} 条数据质量提示，详见运行元数据。")
    return lines


def normalize_series(series: pd.Series) -> pd.Series:
    result = series.copy()
    result.index = pd.to_datetime(result.index).tz_localize(None).normalize()
    result = pd.to_numeric(result, errors="coerce").dropna()
    result = result[~result.index.duplicated(keep="last")]
    return result.sort_index()


def changes_for(series: pd.Series) -> dict[str, float | None]:
    if series.empty:
        return {label: None for label, _ in PERIODS}

    latest_date = series.index.max()
    latest_price = float(series.loc[latest_date])
    changes: dict[str, float | None] = {}

    for label, delta in PERIODS:
        target = latest_date - delta
        history = series.loc[:target]
        if history.empty:
            changes[label] = None
            continue

        reference_price = float(history.iloc[-1])
        if reference_price == 0:
            changes[label] = None
            continue

        changes[label] = (latest_price / reference_price - 1) * 100

    return changes


def historical_values_for(series: pd.Series) -> dict[str, float | None]:
    if series.empty:
        return {label: None for label, _ in PERIODS}

    latest_date = series.index.max()
    values: dict[str, float | None] = {}
    for label, delta in PERIODS:
        target = latest_date - delta
        history = series.loc[:target]
        values[label] = float(history.iloc[-1]) if not history.empty else None
    return values


def format_price(value: float | None) -> str:
    if value is None:
        return "N/A"
    if abs(value) >= 1000:
        return f"{value:,.2f}"
    return f"{value:.2f}"


def format_change(value: float | None) -> str:
    if value is None:
        return "N/A"
    return f"{value:+.2f}%"


def format_market_cap(value: float | None, currency: str) -> str:
    if not currency:
        return ""
    if value is None:
        return "N/A"
    unit = "亿美元" if currency == "USD" else "亿元"
    return f"{value / 100_000_000:,.2f}{unit}"


def market_cap_text(item: AssetResult) -> str:
    return format_market_cap(item.market_cap, item.market_cap_currency)


def sorted_group_items(items: list[AssetResult]) -> list[AssetResult]:
    if not any(item.market_cap is not None for item in items):
        return items
    return sorted(
        items,
        key=lambda item: (
            item.market_cap is None,
            -(item.market_cap or 0),
            item.name,
        ),
    )


def format_card_change(value: float | None) -> str:
    text = format_change(value)
    if value is None:
        return text
    color = "red" if value > 0 else "green" if value < 0 else "grey"
    return f"<font color='{color}'>{text}</font>"


def card_color_for_change(value: float | None) -> str | None:
    if value is None or value == 0:
        return None
    return "red" if value > 0 else "green"


def image_color_for_change(value: float | None) -> tuple[int, int, int]:
    if value is None or value == 0:
        return (17, 24, 39)
    return (220, 38, 38) if value > 0 else (5, 150, 105)


def asset_from_series(
    name: str,
    series: pd.Series,
    unit: str,
    source: str,
    note: str = "",
    market_cap: float | None = None,
    market_cap_currency: str = "",
) -> AssetResult:
    if series.empty:
        return AssetResult(
            name=name,
            date="N/A",
            price=None,
            unit=unit,
            source=source,
            changes=changes_for(series),
            note=note,
            market_cap=market_cap,
            market_cap_currency=market_cap_currency,
        )

    latest_date = series.index.max()
    return AssetResult(
        name=name,
        date=latest_date.strftime("%Y-%m-%d"),
        price=float(series.loc[latest_date]),
        unit=unit,
        source=source,
        changes=changes_for(series),
        note=note,
        market_cap=market_cap,
        market_cap_currency=market_cap_currency,
    )


def fetch_us_stock_daily(symbol: str) -> pd.Series:
    data = ak.stock_us_daily(symbol=symbol)
    if data.empty:
        raise RuntimeError(f"akshare stock_us_daily returned no data for {symbol}")

    series = pd.Series(pd.to_numeric(data["close"], errors="coerce").values, index=pd.to_datetime(data["date"]))
    cutoff = datetime.now() - relativedelta(months=18)
    return normalize_series(series).loc[cutoff:]


def fetch_us_market_cap_rows(symbols: set[str]) -> dict[str, float]:
    rows: dict[str, float] = {}
    if not symbols:
        return rows

    secids = ",".join(f"{prefix}.{symbol}" for symbol in sorted(symbols) for prefix in US_MARKET_PREFIXES)
    response = requests.get(
        "https://push2.eastmoney.com/api/qt/ulist.np/get",
        params={
            "fltt": "2",
            "invt": "2",
            "fields": "f12,f13,f14,f20",
            "secids": secids,
        },
        timeout=20,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/center/gridlist.html"},
    )
    response.raise_for_status()
    payload = response.json()
    diff = ((payload.get("data") or {}).get("diff") or [])  # type: ignore[union-attr]
    raw_items = diff.values() if isinstance(diff, dict) else diff
    for item in raw_items:
        symbol = str(item.get("f12") or "").strip()
        if symbol not in symbols:
            continue
        market_cap = pd.to_numeric(pd.Series([item.get("f20")]), errors="coerce").iloc[0]
        if not pd.isna(market_cap):
            rows[symbol] = float(market_cap)
    return rows


def fetch_foreign_futures_daily(symbol: str) -> pd.Series:
    data = ak.futures_foreign_hist(symbol=symbol)
    if data.empty:
        raise RuntimeError(f"akshare futures_foreign_hist returned no data for {symbol}")

    series = pd.Series(pd.to_numeric(data["close"], errors="coerce").values, index=pd.to_datetime(data["date"]))
    cutoff = datetime.now() - relativedelta(months=18)
    return normalize_series(series).loc[cutoff:]


def fetch_sge_spot_history(symbol: str) -> pd.Series:
    data = ak.spot_hist_sge(symbol=symbol)
    if data.empty:
        raise RuntimeError(f"akshare spot_hist_sge returned no data for {symbol}")

    series = pd.Series(pd.to_numeric(data["close"], errors="coerce").values, index=pd.to_datetime(data["date"]))
    cutoff = datetime.now() - relativedelta(months=18)
    return normalize_series(series).loc[cutoff:]


def fetch_lithium_futures_main() -> pd.Series:
    start_date = (datetime.now() - relativedelta(months=14)).strftime("%Y%m%d")
    data = ak.futures_main_sina(symbol="LC0", start_date=start_date)
    if data.empty:
        raise RuntimeError("akshare futures_main_sina returned no data for LC0")

    series = pd.Series(pd.to_numeric(data["收盘价"], errors="coerce").values, index=pd.to_datetime(data["日期"]))
    return normalize_series(series)


def fetch_cn_etf_daily(symbol: str) -> pd.Series:
    if symbol.startswith("5"):
        sina_symbol = f"sh{symbol}"
    else:
        sina_symbol = f"sz{symbol}"
    data = ak.fund_etf_hist_sina(symbol=sina_symbol)
    if data.empty:
        raise RuntimeError(f"akshare fund_etf_hist_sina returned no data for {symbol}")

    series = pd.Series(pd.to_numeric(data["close"], errors="coerce").values, index=pd.to_datetime(data["date"]))
    cutoff = datetime.now() - relativedelta(months=18)
    return normalize_series(series).loc[cutoff:]


def load_smm_cache() -> pd.DataFrame:
    if not SMM_CACHE.exists():
        return pd.DataFrame(columns=["date", "close"])
    cache = pd.read_csv(SMM_CACHE)
    if not {"date", "close"}.issubset(cache.columns):
        return pd.DataFrame(columns=["date", "close"])
    return cache[["date", "close"]]


def save_smm_cache(records: pd.DataFrame) -> None:
    clean = records.copy()
    clean["date"] = pd.to_datetime(clean["date"]).dt.strftime("%Y-%m-%d")
    clean["close"] = pd.to_numeric(clean["close"], errors="coerce")
    clean = clean.dropna(subset=["date", "close"]).drop_duplicates(subset=["date"], keep="last").sort_values("date")
    clean.to_csv(SMM_CACHE, index=False)


def fetch_smm_battery_lithium_carbonate() -> tuple[pd.Series, str]:
    try:
        response = requests.get(SMM_URL, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        script = soup.find("script", id="__NEXT_DATA__")
        if not script or not script.string:
            raise RuntimeError("SMM page did not include __NEXT_DATA__")

        page_data = json.loads(script.string)["props"]["pageProps"]["datas"]
        records: list[dict[str, object]] = []
        note = "SMM公开页面稳定提供当日报价；历史涨跌幅依赖本地每日缓存，首次运行时历史周期会显示为 N/A。"

        for block in page_data.get("LCP02", {}).get("data", []):
            for row in block.get("data", []):
                if row.get("product_id") == SMM_PRODUCT_ID:
                    records.append({"date": row.get("renew_date"), "close": row.get("average")})

        fresh = pd.DataFrame(records, columns=["date", "close"])
        if fresh.empty:
            raise RuntimeError(f"SMM product {SMM_PRODUCT_ID} not found in page data")
        combined = pd.concat([load_smm_cache(), fresh], ignore_index=True)
        save_smm_cache(combined)
    except Exception as exc:
        cached = load_smm_cache()
        if cached.empty:
            raise
        note = f"SMM抓取失败，使用本地缓存；失败原因：{exc}"

    cached = load_smm_cache()
    series = pd.Series(pd.to_numeric(cached["close"], errors="coerce").values, index=pd.to_datetime(cached["date"]))
    return normalize_series(series), note


def smm_product_cache_path(product_id: str) -> Path:
    return DATA_DIR / f"smm_product_{product_id}.csv"


def load_price_cache(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=["date", "close"])
    cache = pd.read_csv(path)
    if not {"date", "close"}.issubset(cache.columns):
        return pd.DataFrame(columns=["date", "close"])
    return cache[["date", "close"]]


def save_price_cache(path: Path, records: pd.DataFrame) -> None:
    clean = records.copy()
    clean["date"] = pd.to_datetime(clean["date"], format="mixed", errors="coerce").dt.strftime("%Y-%m-%d")
    clean["close"] = pd.to_numeric(clean["close"], errors="coerce")
    clean = clean.dropna(subset=["date", "close"]).drop_duplicates(subset=["date"], keep="last").sort_values("date")
    clean.to_csv(path, index=False)


def price_records_to_series(records: pd.DataFrame) -> pd.Series:
    if records.empty or not {"date", "close"}.issubset(records.columns):
        return pd.Series(dtype=float)
    dates = pd.to_datetime(records["date"], format="mixed", errors="coerce")
    values = pd.to_numeric(records["close"], errors="coerce")
    valid_dates = dates.notna()
    if not valid_dates.any():
        return pd.Series(dtype=float)
    series = pd.Series(values[valid_dates].to_numpy(), index=dates[valid_dates])
    return normalize_series(series)


def qdii_premium_cache_path(symbol: str) -> Path:
    return DATA_DIR / f"qdii_premium_{symbol}.csv"


def qdii_nav_cache_path(symbol: str) -> Path:
    return DATA_DIR / f"qdii_nav_{symbol}.csv"


def fund_nav_cache_path(symbol: str) -> Path:
    return DATA_DIR / f"fund_nav_{symbol}.csv"


def format_qdii_name(symbol: str, name: object) -> str:
    text = str(name or "").strip()
    if not text:
        return symbol
    if symbol in text:
        return text
    return f"{text} {symbol}"


def format_fund_name(symbol: str, name: object) -> str:
    text = re.sub(r"\s+", " ", str(name or "").replace("\u3000", " ")).strip()
    if not text:
        return symbol
    if symbol in text:
        return text
    return f"{text} {symbol}"


def qdii_name_from_spot(symbol: str, fallback_name: str, spot: pd.Series | None) -> str:
    if spot is None:
        return fallback_name
    name = spot.get("名称")
    if pd.isna(name):
        return fallback_name
    return format_qdii_name(symbol, name)


def is_qdii_result(item: AssetResult) -> bool:
    return any(symbol in item.name for symbol in QDII_SYMBOLS)


def is_us_result(item: AssetResult) -> bool:
    return item.name in US_STOCK_NAMES


def is_us_sp500_result(item: AssetResult) -> bool:
    return item.name in US_SP500_NAMES


def is_us_nasdaq_result(item: AssetResult) -> bool:
    return item.name in US_NASDAQ_NAMES


def is_us_individual_result(item: AssetResult) -> bool:
    return is_us_result(item) and not is_us_sp500_result(item) and not is_us_nasdaq_result(item)


def is_qdii_sp500_result(item: AssetResult) -> bool:
    return any(symbol in item.name for symbol in QDII_SP500_SYMBOLS)


def is_qdii_nasdaq_result(item: AssetResult) -> bool:
    return any(symbol in item.name for symbol in QDII_NASDAQ_SYMBOLS)


def is_qdii_hk_result(item: AssetResult) -> bool:
    return any(symbol in item.name for symbol in QDII_HK_SYMBOLS)


def report_group_definitions() -> list[ReportGroup]:
    return [
        ReportGroup(
            "美股",
            is_us_result,
            (
                ReportSubsection("标普", is_us_sp500_result),
                ReportSubsection("纳指", is_us_nasdaq_result),
                ReportSubsection("个股", is_us_individual_result),
            ),
        ),
        ReportGroup(
            "中国QDII",
            is_qdii_result,
            (
                ReportSubsection("标普", is_qdii_sp500_result),
                ReportSubsection("纳指", is_qdii_nasdaq_result),
                ReportSubsection("港股", is_qdii_hk_result),
            ),
        ),
        ReportGroup("黄金", lambda item: "黄金" in item.name or "AUUSDO" in item.name),
        ReportGroup("锂矿锂盐", lambda item: "碳酸锂" in item.name or "锂辉石" in item.name),
    ]


def report_group_sections(results: list[AssetResult], group: ReportGroup) -> list[tuple[str | None, list[AssetResult]]]:
    group_items = [item for item in results if group.predicate(item)]
    if not group_items:
        return []
    if not group.subsections:
        return [(None, sorted_group_items(group_items))]

    sections: list[tuple[str | None, list[AssetResult]]] = []
    seen_ids: set[int] = set()
    for subsection in group.subsections:
        items = [item for item in group_items if subsection.predicate(item)]
        if not items:
            continue
        sections.append((subsection.name, sorted_group_items(items)))
        seen_ids.update(id(item) for item in items)

    other_items = [item for item in group_items if id(item) not in seen_ids]
    if other_items:
        sections.append(("其他", sorted_group_items(other_items)))
    return sections


def ordered_results_for_report(results: list[AssetResult]) -> list[AssetResult]:
    ordered: list[AssetResult] = []
    seen_ids: set[int] = set()
    for group in report_group_definitions():
        for _, section_items in report_group_sections(results, group):
            for item in section_items:
                ordered.append(item)
                seen_ids.add(id(item))
    ordered.extend(item for item in results if id(item) not in seen_ids)
    return ordered


def fetch_eastmoney_qdii_nav_records(
    symbol: str,
    start_date: str = "2000-01-01",
    end_date: str = "2050-01-01",
) -> pd.DataFrame:
    url = "https://api.fund.eastmoney.com/f10/lsjz"
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Referer": f"https://fundf10.eastmoney.com/jjjz_{symbol}.html",
    }
    base_params = {
        "fundCode": symbol,
        "pageSize": "200",
        "startDate": start_date,
        "endDate": end_date,
    }

    def request_page(page_index: int) -> dict[str, object]:
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                params = {**base_params, "pageIndex": str(page_index), "_": round(time.time() * 1000)}
                response = requests.get(url, params=params, headers=headers, timeout=20)
                response.raise_for_status()
                payload = response.json()
                if payload.get("ErrCode") not in (0, "0", None):
                    raise RuntimeError(f"Eastmoney returned ErrCode={payload.get('ErrCode')}: {payload.get('ErrMsg')}")
                return payload
            except Exception as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(1 + attempt)
        raise RuntimeError(f"Eastmoney nav page {page_index} failed for {symbol}: {last_error}") from last_error

    first_payload = request_page(1)
    total_count = int(first_payload.get("TotalCount") or 0)
    page_size = int(first_payload.get("PageSize") or 20)
    total_pages = max(1, (total_count + page_size - 1) // page_size)
    records: list[dict[str, object]] = []

    for page_index in range(1, total_pages + 1):
        payload = first_payload if page_index == 1 else request_page(page_index)
        items = ((payload.get("Data") or {}).get("LSJZList") or [])  # type: ignore[union-attr]
        for item in items:
            records.append({"date": item.get("FSRQ"), "close": item.get("DWJZ")})

    if not records:
        raise RuntimeError(f"Eastmoney nav API returned no rows for {symbol}")
    return pd.DataFrame(records, columns=["date", "close"])


def fetch_cached_eastmoney_nav_series(symbol: str, cache_path: Path, cache_label: str) -> pd.Series:
    cached_records = load_price_cache(cache_path)
    cached_series = price_records_to_series(cached_records)
    start_date = "2000-01-01"
    if not cached_series.empty:
        start_date = cached_series.index.max().strftime("%Y-%m-%d")
    end_date = datetime.now().strftime("%Y-%m-%d")
    fetch_error: Exception | None = None
    for attempt in range(2):
        try:
            fresh = fetch_eastmoney_qdii_nav_records(symbol, start_date=start_date, end_date=end_date)
            fresh_series = price_records_to_series(fresh)
            if fresh_series.empty:
                if cached_series.empty:
                    raise RuntimeError(f"Eastmoney nav API returned no valid nav rows for {symbol}")
                fetch_error = None
                break
            combined = pd.concat(
                [
                    cached_records,
                    pd.DataFrame({"date": fresh_series.index.strftime("%Y-%m-%d"), "close": fresh_series.values}),
                ],
                ignore_index=True,
            )
            save_price_cache(
                cache_path,
                combined,
            )
            fetch_error = None
            break
        except Exception as exc:
            fetch_error = exc
            if attempt == 0:
                time.sleep(2)

    cached_series = price_records_to_series(load_price_cache(cache_path))
    if cached_series.empty:
        if fetch_error is not None:
            raise RuntimeError(f"{cache_label} cache for {symbol} is empty and refresh failed: {fetch_error}") from fetch_error
        raise RuntimeError(f"{cache_label} cache for {symbol} is empty")
    return cached_series


def fetch_qdii_nav_series(symbol: str) -> pd.Series:
    return fetch_cached_eastmoney_nav_series(symbol, qdii_nav_cache_path(symbol), "QDII nav")


def fetch_open_fund_nav_series(symbol: str) -> pd.Series:
    return fetch_cached_eastmoney_nav_series(symbol, fund_nav_cache_path(symbol), "fund nav")


def fetch_open_fund_metadata(symbol: str, fallback_name: str) -> tuple[str, float | None]:
    response = requests.get(
        f"https://fund.eastmoney.com/{symbol}.html",
        timeout=20,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://fund.eastmoney.com/"},
    )
    response.raise_for_status()
    if response.apparent_encoding:
        response.encoding = response.apparent_encoding

    soup = BeautifulSoup(response.text, "html.parser")
    page_text = soup.get_text("\n", strip=True)
    title = soup.title.get_text(" ", strip=True) if soup.title else ""

    name = fallback_name
    name_match = re.search(r"基金名称\s*[：:]\s*([^\n]+)", page_text)
    if name_match:
        name = name_match.group(1)
    else:
        title_match = re.search(rf"(.+?)\({re.escape(symbol)}\)", title)
        if title_match:
            name = title_match.group(1)

    market_cap = None
    scale_match = re.search(r"规模\s*[：:]\s*([0-9,.]+)\s*亿元", page_text)
    if scale_match:
        market_cap = float(scale_match.group(1).replace(",", "")) * 100_000_000

    return format_fund_name(symbol, name), market_cap


def fetch_open_fund_asset(symbol: str, name: str) -> AssetResult:
    display_name = format_fund_name(symbol, name)
    market_cap = None
    metadata_note = ""
    try:
        display_name, market_cap = fetch_open_fund_metadata(symbol, name)
    except Exception as exc:
        metadata_note = f"基金名称/规模抓取失败：{exc}"

    series = fetch_open_fund_nav_series(symbol)
    note = "开放式基金单位净值来自东方财富基金净值；基金规模来自天天基金页面。"
    if metadata_note:
        note = f"{note}{metadata_note}"
    return asset_from_series(
        display_name,
        series,
        "元",
        "东方财富基金净值",
        note,
        market_cap=market_cap,
        market_cap_currency="CNY",
    )


def fetch_qdii_spot_rows(symbols: set[str]) -> dict[str, pd.Series]:
    data = ak.fund_etf_spot_em()
    rows: dict[str, pd.Series] = {}
    for symbol in symbols:
        matched = data[data["代码"].astype(str) == symbol]
        if not matched.empty:
            rows[symbol] = matched.iloc[0]
    return rows


def fetch_qdii_asset(
    symbol: str,
    name: str,
    spot_rows: dict[str, pd.Series],
) -> AssetResult:
    spot = spot_rows.get(symbol)
    display_name = qdii_name_from_spot(symbol, name, spot)
    price_series = fetch_cn_etf_daily(symbol)
    result = asset_from_series(display_name, price_series, "元", "新浪行情/东方财富", market_cap_currency="CNY")
    if spot is None:
        result.note = "QDII现货溢价率抓取失败：东方财富现货列表未返回该基金。"
        return result

    market_cap = pd.to_numeric(pd.Series([spot.get("总市值")]), errors="coerce").iloc[0]
    if not pd.isna(market_cap):
        result.market_cap = float(market_cap)

    discount_rate = pd.to_numeric(pd.Series([spot.get("基金折价率")]), errors="coerce").iloc[0]
    if pd.isna(discount_rate):
        result.note = "QDII现货溢价率抓取失败：基金折价率字段为空。"
        return result

    premium_rate = -float(discount_rate)
    data_date = pd.to_datetime(spot.get("数据日期") or result.date).strftime("%Y-%m-%d")
    cache_path = qdii_premium_cache_path(symbol)

    try:
        nav_series = fetch_qdii_nav_series(symbol)
        aligned = pd.concat([price_series.rename("price"), nav_series.rename("nav")], axis=1, join="inner").dropna()
        if aligned.empty:
            raise RuntimeError(f"price/nav history has no overlapping dates for {symbol}")
        historical = pd.DataFrame(
            {
                "date": aligned.index.strftime("%Y-%m-%d"),
                "close": (aligned["price"] / aligned["nav"] - 1) * 100,
            }
        )
        aligned_date = pd.Timestamp(data_date)
        if aligned_date in aligned.index:
            calculated_premium = float((aligned.loc[aligned_date, "price"] / aligned.loc[aligned_date, "nav"] - 1) * 100)
            mismatch = abs(calculated_premium - premium_rate)
            if mismatch > QDII_PREMIUM_MISMATCH_THRESHOLD:
                result.quality_warnings.append(
                    f"溢价率交叉校验差异 {mismatch:.2f} 个百分点：现货 {premium_rate:.2f}%，"
                    f"价格/NAV {calculated_premium:.2f}%。"
                )
        note_suffix = "历史溢价率用历史收盘价/单位净值-1回填；当天溢价率用东方财富现货折价率反向换算。"
    except Exception as exc:
        historical = load_price_cache(cache_path)
        note_suffix = f"历史溢价率回填失败，改用本地每日缓存；失败原因：{exc}"

    fresh = pd.DataFrame([{"date": data_date, "close": premium_rate}], columns=["date", "close"])
    combined = pd.concat([historical, fresh], ignore_index=True)
    save_price_cache(cache_path, combined)
    cached = load_price_cache(cache_path)
    premium_series = pd.Series(pd.to_numeric(cached["close"], errors="coerce").values, index=pd.to_datetime(cached["date"]))
    premium_series = normalize_series(premium_series)
    result.extra_label = "溢价率"
    result.extra_value = float(premium_series.loc[premium_series.index.max()]) if not premium_series.empty else premium_rate
    result.extra_changes = historical_values_for(premium_series)
    result.note = f"QDII{note_suffix}"
    return result


def fetch_usdcny_rate() -> float:
    response = requests.get(
        "https://hq.sinajs.cn/list=USDCNY",
        timeout=20,
        headers={"Referer": "https://finance.sina.com.cn", "User-Agent": "Mozilla/5.0"},
    )
    response.raise_for_status()
    if '"' not in response.text:
        raise RuntimeError("Sina USDCNY response missing quote payload")
    payload = response.text.split('"', 2)[1]
    parts = payload.split(",")
    for index in (3, 2, 1, 5):
        try:
            rate = float(parts[index])
        except (IndexError, TypeError, ValueError):
            continue
        if rate > 0:
            return rate
    raise RuntimeError(f"Could not parse USDCNY from Sina response: {response.text[:200]}")


def fetch_smm_new_energy_product(config: dict[str, object]) -> tuple[pd.Series, str, str]:
    product_id = str(config["product_id"])
    fallback_unit = str(config["fallback_unit"])
    price_field = str(config.get("price_field") or "average")
    convert_usd_to_cny = bool(config.get("convert_usd_to_cny"))
    cache_path = smm_product_cache_path(product_id)
    try:
        response = requests.get(SMM_NEW_ENERGY_URL, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        script = soup.find("script", id="__NEXT_DATA__")
        if not script or not script.string:
            raise RuntimeError("SMM new energy page did not include __NEXT_DATA__")

        page_props = json.loads(script.string)["props"]["pageProps"]
        product = None
        for table in page_props.get("tableData", []):
            for row in table.get("products", []):
                if row.get("product_id") == product_id:
                    product = row
                    break
            if product:
                break

        if not product:
            raise RuntimeError(f"SMM product {product_id} not found")

        raw_value = product.get(price_field)
        if raw_value is None:
            raise RuntimeError(f"SMM product {product_id} missing price field {price_field}")
        value = float(raw_value)
        unit = str(product.get("unit") or fallback_unit)
        note_parts = [f"SMM产品ID {product_id}", f"取区间低值字段 {price_field}"]
        if convert_usd_to_cny:
            rate = fetch_usdcny_rate()
            value = value * rate
            unit = "元/吨"
            note_parts.append(f"按新浪 USDCNY={rate:.4f} 换算人民币")

        fresh = pd.DataFrame(
            [{"date": product.get("renew_date"), "close": value}],
            columns=["date", "close"],
        )
        combined = pd.concat([load_price_cache(cache_path), fresh], ignore_index=True)
        save_price_cache(cache_path, combined)
        note_parts.append("历史涨跌幅依赖本地每日缓存，首次运行时历史周期会显示为 N/A。")
        note = "；".join(note_parts)
    except Exception as exc:
        cached = load_price_cache(cache_path)
        if cached.empty:
            raise
        unit = fallback_unit
        note = f"SMM产品ID {product_id}；SMM抓取失败，使用本地缓存；失败原因：{exc}"

    cached = load_price_cache(cache_path)
    series = pd.Series(pd.to_numeric(cached["close"], errors="coerce").values, index=pd.to_datetime(cached["date"]))
    return normalize_series(series), unit, note


def safe_fetch(
    name: str,
    unit: str,
    source: str,
    fetcher: Callable[[], pd.Series],
    note: str = "",
    market_cap: float | None = None,
    market_cap_currency: str = "",
) -> AssetResult:
    try:
        return asset_from_series(
            name,
            fetcher(),
            unit=unit,
            source=source,
            note=note,
            market_cap=market_cap,
            market_cap_currency=market_cap_currency,
        )
    except Exception as exc:
        return AssetResult(
            name=name,
            date="N/A",
            price=None,
            unit=unit,
            source=source,
            changes={label: None for label, _ in PERIODS},
            note=f"抓取失败：{exc}",
            market_cap=market_cap,
            market_cap_currency=market_cap_currency,
        )


def collect_assets() -> list[AssetResult]:
    try:
        us_market_caps = fetch_us_market_cap_rows(set(US_MARKET_CAP_SYMBOLS.values()))
    except Exception:
        us_market_caps = {}

    results = [
        safe_fetch(
            "QQQ",
            "USD",
            "新浪财经/akshare",
            lambda: fetch_us_stock_daily("QQQ"),
            market_cap=us_market_caps.get("QQQ"),
            market_cap_currency="USD",
        ),
        safe_fetch(
            "QQQM",
            "USD",
            "新浪财经/akshare",
            lambda: fetch_us_stock_daily("QQQM"),
            market_cap=us_market_caps.get("QQQM"),
            market_cap_currency="USD",
        ),
        safe_fetch(
            "标普500ETF SPY",
            "USD",
            "新浪财经/akshare",
            lambda: fetch_us_stock_daily("SPY"),
            market_cap=us_market_caps.get("SPY"),
            market_cap_currency="USD",
        ),
        safe_fetch(
            "标普500ETF VOO",
            "USD",
            "新浪财经/akshare",
            lambda: fetch_us_stock_daily("VOO"),
            market_cap=us_market_caps.get("VOO"),
            market_cap_currency="USD",
        ),
        safe_fetch(
            "英伟达 NVDA",
            "USD",
            "新浪财经/akshare",
            lambda: fetch_us_stock_daily("NVDA"),
            market_cap=us_market_caps.get("NVDA"),
            market_cap_currency="USD",
        ),
        safe_fetch(
            "苹果 AAPL",
            "USD",
            "新浪财经/akshare",
            lambda: fetch_us_stock_daily("AAPL"),
            market_cap=us_market_caps.get("AAPL"),
            market_cap_currency="USD",
        ),
        safe_fetch(
            "谷歌 GOOGL",
            "USD",
            "新浪财经/akshare",
            lambda: fetch_us_stock_daily("GOOGL"),
            market_cap=us_market_caps.get("GOOGL"),
            market_cap_currency="USD",
        ),
        safe_fetch(
            "SpaceX SPCX",
            "USD",
            "新浪财经/akshare",
            lambda: fetch_us_stock_daily("SPCX"),
            market_cap=us_market_caps.get("SPCX"),
            market_cap_currency="USD",
        ),
        safe_fetch("黄金现货 Au99.99", "元/克", "上海黄金交易所/akshare", lambda: fetch_sge_spot_history("Au99.99")),
        safe_fetch("伦敦金现 AUUSDO", "USD/oz", "新浪外盘 XAU/akshare", lambda: fetch_foreign_futures_daily("XAU")),
        safe_fetch("碳酸锂期货主连 LC0", "元/吨", "新浪期货/akshare", fetch_lithium_futures_main),
    ]

    for symbol, name in GOLD_FUND_ASSETS:
        try:
            results.append(fetch_open_fund_asset(symbol, name))
        except Exception as exc:
            results.append(
                AssetResult(
                    name=name,
                    date="N/A",
                    price=None,
                    unit="元",
                    source="东方财富基金净值",
                    changes={label: None for label, _ in PERIODS},
                    note=f"抓取失败：{exc}",
                    market_cap_currency="CNY",
                )
            )

    try:
        qdii_spot_rows = fetch_qdii_spot_rows({symbol for symbol, _ in QDII_ETF_ASSETS})
    except Exception as exc:
        qdii_spot_rows = {}
        qdii_spot_error = str(exc)
    else:
        qdii_spot_error = ""

    for symbol, name in QDII_ETF_ASSETS:
        try:
            qdii_result = fetch_qdii_asset(symbol, name, qdii_spot_rows)
            if qdii_spot_error and not qdii_result.note:
                qdii_result.note = f"QDII现货溢价率抓取失败：{qdii_spot_error}"
            results.append(qdii_result)
        except Exception as exc:
            results.append(
                AssetResult(
                    name=name,
                    date="N/A",
                    price=None,
                    unit="元",
                    source="新浪行情/东方财富",
                    changes={label: None for label, _ in PERIODS},
                    note=f"抓取失败：{exc}",
                    market_cap_currency="CNY",
                )
            )

    for symbol, name in QDII_OPEN_FUND_ASSETS:
        try:
            results.append(fetch_open_fund_asset(symbol, name))
        except Exception as exc:
            results.append(
                AssetResult(
                    name=name,
                    date="N/A",
                    price=None,
                    unit="元",
                    source="东方财富基金净值",
                    changes={label: None for label, _ in PERIODS},
                    note=f"抓取失败：{exc}",
                    market_cap_currency="CNY",
                )
            )

    try:
        smm_series, smm_note = fetch_smm_battery_lithium_carbonate()
        results.append(asset_from_series("SMM电池级碳酸锂现货", smm_series, "元/吨", "SMM", smm_note))
    except Exception as exc:
        results.append(
            AssetResult(
                name="SMM电池级碳酸锂现货",
                date="N/A",
                price=None,
                unit="元/吨",
                source="SMM",
                changes={label: None for label, _ in PERIODS},
                note=f"抓取失败：{exc}",
            )
        )

    for config in SMM_NEW_ENERGY_PRODUCTS:
        product_name = str(config["name"])
        try:
            series, unit, note = fetch_smm_new_energy_product(config)
            results.append(asset_from_series(product_name, series, unit, "SMM", note))
        except Exception as exc:
            results.append(
                AssetResult(
                    name=product_name,
                    date="N/A",
                    price=None,
                    unit="",
                    source="SMM",
                    changes={label: None for label, _ in PERIODS},
                    note=f"抓取失败：{exc}",
                )
            )

    return results


def render_report(results: list[AssetResult], quality_issues: list[DataQualityIssue] | None = None) -> str:
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S %Z").strip()
    headers = ["标的", "日期", "最新价", "总市值", "附加指标", *[label for label, _ in PERIODS], "来源"]
    lines = [
        "# 每日市场价格报告",
        "",
        f"生成时间：{generated_at}",
    ]
    lines.extend(format_quality_summary(quality_issues if quality_issues is not None else assess_data_quality(results)))
    lines.extend(
        [
            "",
            "| " + " | ".join(headers) + " |",
            "| " + " | ".join(["---"] * len(headers)) + " |",
        ]
    )

    for result in ordered_results_for_report(results):
        row = [
            result.name,
            result.date,
            f"{format_price(result.price)} {result.unit}" if result.price is not None else "N/A",
            market_cap_text(result),
            f"{result.extra_label} {format_change(result.extra_value)}" if result.extra_label else "",
            *[format_change(result.changes.get(label)) for label, _ in PERIODS],
            result.source,
        ]
        lines.append("| " + " | ".join(row) + " |")

    notes = [result for result in results if result.note]
    if notes:
        lines.extend(["", "## 备注"])
        for result in notes:
            lines.append(f"- {result.name}：{result.note}")

    lines.extend(
        [
            "",
            "说明：涨跌幅按最新可得交易/报价日，对比目标日期之前最近一个可得价格计算。",
        ]
    )
    return "\n".join(lines) + "\n"


def render_feishu_card(results: list[AssetResult]) -> dict[str, object]:
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    groups = report_group_definitions()

    elements: list[dict[str, object]] = [
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": f"生成时间：{generated_at}\n说明：涨跌幅按最新可得交易/报价日，对比目标日期之前最近一个可得价格计算。",
            },
        },
        {"tag": "hr"},
    ]

    for group in groups:
        sections = report_group_sections(results, group)
        if not sections:
            continue
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": f"**{group.name}**"}})
        for subsection_name, group_items in sections:
            if subsection_name:
                elements.append({"tag": "div", "text": {"tag": "lark_md", "content": f"**{subsection_name}**"}})
            for item in group_items:
                price = f"{format_price(item.price)} {item.unit}" if item.price is not None else "N/A"
                price_color = card_color_for_change(item.changes.get("1日"))
                if price_color:
                    price = f"<font color='{price_color}'>{price}</font>"
                extra = ""
                if item.extra_label:
                    extra = f"\n{item.extra_label} {format_card_change(item.extra_value)}"
                cap = market_cap_text(item)
                cap_suffix = f" ｜ 总市值 {cap}" if cap else ""
                content = (
                    f"**{item.name}**\n"
                    f"{price} ｜ {item.date}{cap_suffix}{extra}\n"
                    f"1日 {format_card_change(item.changes.get('1日'))}   "
                    f"7日 {format_card_change(item.changes.get('7日'))}   "
                    f"30日 {format_card_change(item.changes.get('30日'))}   "
                    f"3月 {format_card_change(item.changes.get('3个月'))}   "
                    f"6月 {format_card_change(item.changes.get('半年'))}   "
                    f"1年 {format_card_change(item.changes.get('1年'))}"
                )
                if item.extra_label:
                    content += (
                        f"\n溢1日 {format_card_change(item.extra_changes.get('1日'))}   "
                        f"溢7日 {format_card_change(item.extra_changes.get('7日'))}   "
                        f"溢30日 {format_card_change(item.extra_changes.get('30日'))}   "
                        f"溢3月 {format_card_change(item.extra_changes.get('3个月'))}   "
                        f"溢6月 {format_card_change(item.extra_changes.get('半年'))}   "
                        f"溢1年 {format_card_change(item.extra_changes.get('1年'))}"
                    )
                elements.append({"tag": "div", "text": {"tag": "lark_md", "content": content}})
        elements.append({"tag": "hr"})

    notes = [item for item in results if item.note]
    if notes:
        note_lines = "\n".join(f"- {item.name}：{item.note}" for item in notes[:5])
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": f"**备注**\n{note_lines}"}})

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "blue",
            "title": {"tag": "plain_text", "content": "每日市场价格报告"},
        },
        "elements": elements,
    }


def load_report_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/System/Library/Fonts/STHeiti Medium.ttc" if bold else "/System/Library/Fonts/STHeiti Light.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/Library/Fonts/Arial Unicode.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> int:
    bbox = draw.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0]


def fit_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.ImageFont,
    max_width: int,
    suffix: str = "...",
) -> str:
    if text_width(draw, text, font) <= max_width:
        return text
    candidate = text
    while candidate and text_width(draw, candidate + suffix, font) > max_width:
        candidate = candidate[:-1]
    return candidate + suffix if candidate else suffix


def render_report_image(results: list[AssetResult], output_path: Path) -> Path:
    width = 1080
    margin = 48
    header_height = 170
    group_gap = 34
    subsection_gap = 30
    card_gap = 18
    base_card_height = 136
    extra_card_height = 210
    footer_height = 110
    groups = report_group_definitions()
    visible_groups = [(group.name, report_group_sections(results, group)) for group in groups]
    visible_groups = [(name, sections) for name, sections in visible_groups if sections]
    height = (
        header_height
        + footer_height
        + sum(
            group_gap
            + sum(
                (subsection_gap if subsection_name else 0)
                + sum(extra_card_height if item.extra_label else base_card_height for item in items)
                + max(0, len(items) - 1) * card_gap
                for subsection_name, items in sections
            )
            for _, sections in visible_groups
        )
        + 150
    )

    colors = {
        "header": (21, 61, 101),
        "bg": (246, 248, 250),
        "card": (255, 255, 255),
        "border": (222, 226, 230),
        "text": (17, 24, 39),
        "muted": (107, 114, 128),
        "red": (220, 38, 38),
        "green": (5, 150, 105),
        "pill_border": (229, 231, 235),
    }
    fonts = {
        "title": load_report_font(40, bold=True),
        "time": load_report_font(22),
        "legend": load_report_font(20, bold=True),
        "group": load_report_font(28, bold=True),
        "subgroup": load_report_font(22, bold=True),
        "name": load_report_font(25, bold=True),
        "date": load_report_font(21),
        "price": load_report_font(31),
        "pill": load_report_font(18),
        "footer": load_report_font(20),
    }

    image = Image.new("RGB", (width, height), colors["bg"])
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, width, header_height), fill=colors["header"])
    draw.text((margin, 44), "每日市场价格报告", font=fonts["title"], fill=(255, 255, 255))
    draw.text((margin, 106), datetime.now().strftime("%Y-%m-%d %H:%M:%S"), font=fonts["time"], fill=(226, 232, 240))
    draw.text((780, 109), "红涨 · 绿跌", font=fonts["legend"], fill=(226, 232, 240))

    y = header_height + 30
    for group_name, sections in visible_groups:
        draw.text((margin, y), group_name, font=fonts["group"], fill=colors["text"])
        y += group_gap + 4
        for subsection_name, items in sections:
            if subsection_name:
                draw.text((margin + 4, y), subsection_name, font=fonts["subgroup"], fill=colors["muted"])
                y += subsection_gap
            for item in items:
                card_height = extra_card_height if item.extra_label else base_card_height
                x0 = margin
                y0 = y
                x1 = width - margin
                y1 = y + card_height
                draw.rounded_rectangle((x0, y0, x1, y1), radius=18, fill=colors["card"], outline=colors["border"], width=1)

                cap = market_cap_text(item)
                name_max_width = 520 if cap else 700
                name = fit_text(draw, item.name, fonts["name"], name_max_width)
                draw.text((x0 + 26, y0 + 18), name, font=fonts["name"], fill=colors["text"])
                draw.text((x1 - 190, y0 + 24), item.date, font=fonts["date"], fill=colors["muted"])
                if cap:
                    cap_text = fit_text(draw, f"总市值 {cap}", fonts["date"], 250)
                    cap_x = x1 - text_width(draw, cap_text, fonts["date"]) - 220
                    draw.text((cap_x, y0 + 24), cap_text, font=fonts["date"], fill=colors["muted"])

                price = f"{format_price(item.price)} {item.unit}" if item.price is not None else "N/A"
                draw.text(
                    (x0 + 26, y0 + 58),
                    price,
                    font=fonts["price"],
                    fill=image_color_for_change(item.changes.get("1日")),
                )
                if item.extra_label:
                    extra_text = f"当前{item.extra_label} {format_change(item.extra_value)}"
                    extra_w = text_width(draw, extra_text, fonts["pill"]) + 24
                    draw.rounded_rectangle(
                        (x1 - extra_w - 26, y0 + 60, x1 - 26, y0 + 92),
                        radius=16,
                        fill=(255, 247, 237),
                        outline=(253, 186, 116),
                        width=1,
                    )
                    draw.text(
                        (x1 - extra_w - 14, y0 + 65),
                        extra_text,
                        font=fonts["pill"],
                        fill=image_color_for_change(item.extra_value),
                    )

                pill_x = x0 + 26
                pill_y = y0 + 96 if item.extra_label else y0 + 102
                if item.extra_label:
                    draw.line((x0 + 24, y0 + 102, x1 - 24, y0 + 102), fill=colors["pill_border"], width=1)
                    draw.text((x0 + 26, pill_y - 3), "价格涨跌幅", font=fonts["pill"], fill=colors["muted"])
                    pill_x = x0 + 140
                for display_label, change_key in IMAGE_PERIODS:
                    value = item.changes.get(change_key)
                    text = f"{display_label}{format_change(value)}"
                    pill_w = text_width(draw, text, fonts["pill"]) + 18
                    draw.rounded_rectangle(
                        (pill_x, pill_y - 6, pill_x + pill_w, pill_y + 26),
                        radius=16,
                        fill=(255, 255, 255),
                        outline=colors["pill_border"],
                        width=1,
                    )
                    draw.text((pill_x + 9, pill_y - 3), text, font=fonts["pill"], fill=image_color_for_change(value))
                    pill_x += pill_w + 8

                if item.extra_label:
                    pill_x = x0 + 140
                    pill_y = y0 + 146
                    draw.text((x0 + 26, pill_y - 3), "历史溢价率", font=fonts["pill"], fill=colors["muted"])
                    for display_label, change_key in IMAGE_PERIODS:
                        value = item.extra_changes.get(change_key)
                        text = f"{display_label}{format_change(value)}"
                        pill_w = text_width(draw, text, fonts["pill"]) + 18
                        draw.rounded_rectangle(
                            (pill_x, pill_y - 6, pill_x + pill_w, pill_y + 26),
                            radius=16,
                            fill=(255, 255, 255),
                            outline=colors["pill_border"],
                            width=1,
                        )
                        draw.text((pill_x + 9, pill_y - 3), text, font=fonts["pill"], fill=image_color_for_change(value))
                        pill_x += pill_w + 8

                y += card_height + card_gap
        y += 16

    footer = "数据源：akshare / SMM / 新浪行情 / 东方财富；SMM与QDII溢价率历史随本地缓存逐日补齐"
    draw.text((margin, height - 62), footer, font=fonts["footer"], fill=colors["muted"])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path, "PNG", optimize=True)
    return output_path


def post_webhooks(report: str) -> None:
    errors: list[str] = []
    feishu_url = os.environ.get("FEISHU_BOT_WEBHOOK_URL")
    if feishu_url:
        try:
            requests.post(
                feishu_url,
                json={"msg_type": "text", "content": {"text": report[:3500]}},
                timeout=20,
            ).raise_for_status()
        except Exception as exc:
            errors.append(f"feishu webhook: {exc}")

    slack_url = os.environ.get("SLACK_WEBHOOK_URL")
    if slack_url:
        try:
            requests.post(slack_url, json={"text": report[:3500]}, timeout=20).raise_for_status()
        except Exception as exc:
            errors.append(f"slack webhook: {exc}")

    if errors:
        raise RuntimeError("; ".join(errors))


def webhooks_configured() -> bool:
    return bool(os.environ.get("FEISHU_BOT_WEBHOOK_URL") or os.environ.get("SLACK_WEBHOOK_URL"))


def feishu_configured() -> bool:
    return bool(os.environ.get("FEISHU_REPORT_USER_ID") or os.environ.get("FEISHU_REPORT_CHAT_ID"))


def find_message_id(payload: object) -> str:
    if isinstance(payload, dict):
        for key in ("message_id", "messageId", "id"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value
        for value in payload.values():
            found = find_message_id(value)
            if found:
                return found
    if isinstance(payload, list):
        for item in payload:
            found = find_message_id(item)
            if found:
                return found
    return ""


def extract_message_id(stdout: str) -> str:
    if not stdout.strip():
        return ""
    try:
        return find_message_id(json.loads(stdout))
    except json.JSONDecodeError:
        return ""


def send_feishu(report: str, report_date: str, results: list[AssetResult]) -> DeliveryResult:
    user_id = os.environ.get("FEISHU_REPORT_USER_ID")
    chat_id = os.environ.get("FEISHU_REPORT_CHAT_ID")
    send_as = os.environ.get("FEISHU_REPORT_SEND_AS", "bot")
    if not user_id and not chat_id:
        return DeliveryResult(
            channel="feishu",
            configured=False,
            ok=True,
            required=False,
            message="skipped: FEISHU_REPORT_USER_ID/FEISHU_REPORT_CHAT_ID not configured",
        )

    lark_cli = shutil.which("lark-cli") or "/usr/local/bin/lark-cli"
    target_flag = "--chat-id" if chat_id else "--user-id"
    target_value = chat_id or user_id
    message_format = os.environ.get("FEISHU_REPORT_FORMAT", "card")
    if message_format == "markdown":
        content_flag = "--markdown"
        content_value = report[:3500]
        command_cwd = None
    elif message_format == "image":
        image_path = render_report_image(results, REPORTS_DIR / f"{report_date}.png")
        content_flag = "--image"
        content_value = f"./{image_path.name}"
        command_cwd = REPORTS_DIR
    else:
        content_flag = "--content"
        content_value = json.dumps(render_feishu_card(results), ensure_ascii=False)
        command_cwd = None

    stable_source = "\n".join(line for line in report.splitlines() if not line.startswith("生成时间："))
    style_version = IMAGE_STYLE_VERSION if message_format == "image" else CARD_STYLE_VERSION
    stable_message = f"{message_format}\n{style_version}\n{stable_source}"
    report_hash = hashlib.sha256(stable_message.encode("utf-8")).hexdigest()[:10]
    idempotency_key = f"market-report-{report_date}-{report_hash}"
    command = [
        lark_cli,
        "im",
        "+messages-send",
        "--as",
        send_as,
        target_flag,
        target_value,
        content_flag,
        content_value,
        "--idempotency-key",
        idempotency_key,
        "--json",
    ]
    if message_format not in {"markdown", "image"}:
        command.extend(["--msg-type", "interactive"])

    try:
        completed = subprocess.run(command, check=True, cwd=command_cwd, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        details = "\n".join(
            part
            for part in (str(exc), exc.stderr or "", exc.stdout or "")
            if part
        )
        raise RuntimeError(f"lark-cli failed: {details}") from exc
    return DeliveryResult(
        channel="feishu",
        configured=True,
        ok=True,
        required=True,
        message="sent",
        message_id=extract_message_id(completed.stdout),
    )


def deliver_report(report: str, report_date: str, results: list[AssetResult]) -> list[DeliveryResult]:
    delivery_results: list[DeliveryResult] = []

    if webhooks_configured():
        try:
            post_webhooks(report)
            delivery_results.append(
                DeliveryResult(channel="webhooks", configured=True, ok=True, required=False, message="sent")
            )
        except Exception as exc:
            message = f"webhooks delivery failed: {exc}"
            delivery_results.append(
                DeliveryResult(channel="webhooks", configured=True, ok=False, required=False, error=str(exc))
            )
            print(f"[WARN] {message}", file=sys.stderr)
    else:
        delivery_results.append(
            DeliveryResult(
                channel="webhooks",
                configured=False,
                ok=True,
                required=False,
                message="skipped: no webhook configured",
            )
        )

    if feishu_configured():
        try:
            delivery_results.append(send_feishu(report, report_date, results))
        except Exception as exc:
            message = f"feishu delivery failed: {exc}"
            delivery_results.append(
                DeliveryResult(channel="feishu", configured=True, ok=False, required=True, error=str(exc))
            )
            print(f"[ERROR] {message}", file=sys.stderr)
    else:
        delivery_results.append(
            DeliveryResult(
                channel="feishu",
                configured=False,
                ok=True,
                required=False,
                message="skipped: FEISHU_REPORT_USER_ID/FEISHU_REPORT_CHAT_ID not configured",
            )
        )

    if not webhooks_configured() and not feishu_configured():
        print("[WARN] no delivery target configured; report saved locally only", file=sys.stderr)

    return delivery_results


def strict_delivery_failed(delivery_results: list[DeliveryResult]) -> bool:
    return any(result.required and result.configured and not result.ok for result in delivery_results)


def write_run_metadata(
    report_date: str,
    generated_at: datetime,
    quality_issues: list[DataQualityIssue],
    delivery_results: list[DeliveryResult],
    exit_code: int,
) -> None:
    payload = {
        "version": PROJECT_VERSION,
        "report_date": report_date,
        "generated_at": generated_at.isoformat(timespec="seconds"),
        "exit_code": exit_code,
        "data_quality": {
            "issue_count": len(quality_issues),
            "issues": [asdict(issue) for issue in quality_issues],
        },
        "delivery": [asdict(result) for result in delivery_results],
        "errors": [
            result.error
            for result in delivery_results
            if result.error
        ],
    }
    daily_path = REPORTS_DIR / f"{report_date}.run.json"
    latest_path = REPORTS_DIR / "latest.run.json"
    content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    daily_path.write_text(content, encoding="utf-8")
    latest_path.write_text(content, encoding="utf-8")


def load_plist(path: Path) -> dict[str, object]:
    return plistlib.loads(path.read_bytes())


def start_calendar_intervals(plist: dict[str, object]) -> list[dict[str, object]]:
    value = plist.get("StartCalendarInterval")
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


def schedule_matches_expected(plist: dict[str, object]) -> bool:
    for interval in start_calendar_intervals(plist):
        if interval.get("Hour") == EXPECTED_REPORT_HOUR and interval.get("Minute") == EXPECTED_REPORT_MINUTE:
            return True
    return False


def check_duplicate_launchd_jobs(plist_path: Path) -> list[str]:
    messages: list[str] = []
    try:
        candidates = list(plist_path.parent.glob("*.plist"))
    except OSError as exc:
        return [f"WARN: 无法扫描 LaunchAgents 目录：{exc}"]

    for candidate in candidates:
        if candidate == plist_path:
            continue
        try:
            data = load_plist(candidate)
        except Exception:
            continue
        label = str(data.get("Label", ""))
        program_args = " ".join(str(item) for item in data.get("ProgramArguments", []) if item)
        working_dir = str(data.get("WorkingDirectory", ""))
        haystack = f"{label} {program_args} {working_dir}"
        if "market_daily_report" in haystack or "market-daily-report" in haystack:
            messages.append(f"ERROR: 发现疑似重复旧任务：{candidate}")
    return messages


def check_launchd_health(plist_path: Path | None = None) -> HealthCheckResult:
    path = plist_path or Path(os.environ.get("MARKET_REPORT_LAUNCHD_PLIST", str(LAUNCHD_PLIST)))
    messages: list[str] = []

    if not path.exists():
        return HealthCheckResult(False, [f"ERROR: LaunchAgent plist 不存在：{path}"])

    try:
        plist = load_plist(path)
    except Exception as exc:
        return HealthCheckResult(False, [f"ERROR: 无法读取 LaunchAgent plist：{exc}"])

    label = plist.get("Label")
    if label != LAUNCHD_LABEL:
        messages.append(f"ERROR: Label 应为 {LAUNCHD_LABEL}，实际为 {label}")

    if schedule_matches_expected(plist):
        messages.append("OK: 定时触发为 9:00")
    else:
        messages.append("ERROR: 定时触发必须为 9:00")

    program_args = plist.get("ProgramArguments")
    if not isinstance(program_args, list) or not program_args:
        messages.append("ERROR: ProgramArguments 为空")
        program_path = None
    else:
        program_path = Path(str(program_args[0])).expanduser()

    working_directory_value = plist.get("WorkingDirectory")
    if not isinstance(working_directory_value, str) or not working_directory_value:
        messages.append("ERROR: WorkingDirectory 为空")
        working_directory = None
    else:
        working_directory = Path(working_directory_value).expanduser()

    if working_directory is not None:
        if not working_directory.exists():
            messages.append(f"ERROR: WorkingDirectory 不存在：{working_directory}")
        expected_program = working_directory / "run_daily_report.sh"
        if program_path == expected_program:
            messages.append("OK: ProgramArguments 指向部署目录下的 run_daily_report.sh")
        else:
            messages.append(f"ERROR: ProgramArguments 应为 {expected_program}，实际为 {program_path}")

        deployed_version_path = working_directory / "VERSION"
        if not deployed_version_path.exists():
            messages.append(f"ERROR: 部署目录缺少 VERSION：{deployed_version_path}")
        else:
            deployed_version = deployed_version_path.read_text(encoding="utf-8").strip()
            if deployed_version == PROJECT_VERSION:
                messages.append(f"OK: 部署版本与当前版本一致：{PROJECT_VERSION}")
            else:
                messages.append(f"ERROR: 部署版本 {deployed_version} 与当前版本 {PROJECT_VERSION} 不一致")

    env_vars = plist.get("EnvironmentVariables")
    if not isinstance(env_vars, dict):
        messages.append("ERROR: EnvironmentVariables 为空")
    else:
        if not env_vars.get("FEISHU_REPORT_USER_ID") and not env_vars.get("FEISHU_REPORT_CHAT_ID"):
            messages.append("ERROR: 缺少 FEISHU_REPORT_USER_ID 或 FEISHU_REPORT_CHAT_ID")
        else:
            messages.append("OK: 飞书接收目标已配置")
        if env_vars.get("FEISHU_REPORT_FORMAT") != "image":
            messages.append("WARN: FEISHU_REPORT_FORMAT 不是 image，可能不会发送新版图片模板")
        if env_vars.get("FEISHU_REPORT_SEND_AS") != "bot":
            messages.append("WARN: FEISHU_REPORT_SEND_AS 不是 bot")

    messages.extend(check_duplicate_launchd_jobs(path))
    ok = not any(message.startswith("ERROR:") for message in messages)
    return HealthCheckResult(ok, messages)


def run_health_check() -> int:
    result = check_launchd_health()
    for message in result.messages:
        stream = sys.stderr if message.startswith("ERROR:") else sys.stdout
        print(message, file=stream)
    return 0 if result.ok else 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate and deliver the daily market report.")
    parser.add_argument("--no-send", action="store_true", help="generate local report files without sending")
    parser.add_argument("--health-check", action="store_true", help="validate launchd deployment without fetching data")
    return parser.parse_args([] if argv is None else argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.health_check:
        return run_health_check()

    ensure_dirs()
    generated_at = datetime.now()
    results = collect_assets()
    quality_issues = assess_data_quality(results)
    report = render_report(results, quality_issues)

    today = generated_at.strftime("%Y-%m-%d")
    report_path = REPORTS_DIR / f"{today}.md"
    latest_path = REPORTS_DIR / "latest.md"
    report_path.write_text(report, encoding="utf-8")
    latest_path.write_text(report, encoding="utf-8")

    if args.no_send:
        delivery_results = [
            DeliveryResult(
                channel="delivery",
                configured=False,
                ok=True,
                required=False,
                message="skipped by --no-send",
            )
        ]
    else:
        delivery_results = deliver_report(report, today, results)
    exit_code = 1 if strict_delivery_failed(delivery_results) else 0
    write_run_metadata(today, generated_at, quality_issues, delivery_results, exit_code)
    print(report)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

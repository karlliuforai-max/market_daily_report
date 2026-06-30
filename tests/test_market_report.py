import contextlib
import io
import json
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd

import market_report


class FakeResponse:
    def __init__(
        self,
        text: str = "",
        status_error: Exception | None = None,
        json_data: dict[str, object] | None = None,
    ) -> None:
        self.text = text
        self.status_error = status_error
        self.json_data = json_data or {}

    def raise_for_status(self) -> None:
        if self.status_error:
            raise self.status_error

    def json(self) -> dict[str, object]:
        return self.json_data


class EncodedHtmlResponse:
    def __init__(self, html: str, encoding: str = "ISO-8859-1", apparent_encoding: str = "UTF-8-SIG") -> None:
        self.content = html.encode("utf-8-sig")
        self.encoding = encoding
        self.apparent_encoding = apparent_encoding

    @property
    def text(self) -> str:
        return self.content.decode(self.encoding)

    def raise_for_status(self) -> None:
        return None


def smm_page_with_products(products: list[dict[str, object]]) -> str:
    payload = {
        "props": {
            "pageProps": {
                "datas": {
                    "LCP02": {
                        "data": [
                            {
                                "data": products,
                            }
                        ]
                    }
                }
            }
        }
    }
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script>'


class MarketReportTests(unittest.TestCase):
    def test_project_version_matches_version_file(self) -> None:
        version_text = (market_report.BASE_DIR / "VERSION").read_text(encoding="utf-8").strip()

        self.assertRegex(version_text, r"^\d+\.\d+\.\d+$")
        self.assertEqual(market_report.PROJECT_VERSION, version_text)

    def test_qdii_config_includes_requested_sp500_etfs(self) -> None:
        requested_symbols = {"159655", "159612", "513500", "513650"}
        configured_symbols = {symbol for symbol, _ in market_report.QDII_ASSETS}

        self.assertTrue(requested_symbols.issubset(configured_symbols))
        for symbol, name in market_report.QDII_ASSETS:
            self.assertIn(symbol, name)
            self.assertIn(name, market_report.QDII_NAMES)

    def test_qdii_config_matches_image_list(self) -> None:
        requested_symbols = {
            "513110",
            "159696",
            "159501",
            "159660",
            "513870",
            "159941",
            "513100",
            "159655",
            "159612",
            "513500",
            "513650",
            "013402",
            "024247",
        }
        configured_symbols = {symbol for symbol, _ in market_report.QDII_ASSETS}

        self.assertEqual(configured_symbols, requested_symbols)
        for symbol, name in market_report.QDII_ASSETS:
            self.assertIn(symbol, name)
            self.assertIn(name, market_report.QDII_NAMES)

    def test_gold_fund_config_includes_requested_fund(self) -> None:
        configured_symbols = {symbol for symbol, _ in market_report.GOLD_FUND_ASSETS}

        self.assertIn("000216", configured_symbols)
        for symbol, name in market_report.GOLD_FUND_ASSETS:
            self.assertIn(symbol, name)

    def test_qdii_config_includes_requested_hk_funds(self) -> None:
        requested_symbols = {"013402", "024247"}
        configured_symbols = {symbol for symbol, _ in market_report.QDII_OPEN_FUND_ASSETS}

        self.assertTrue(requested_symbols.issubset(configured_symbols))
        self.assertTrue(requested_symbols.issubset(market_report.QDII_HK_SYMBOLS))

    def test_format_market_cap_uses_yi_units(self) -> None:
        self.assertEqual(market_report.format_market_cap(12_345_000_000, "CNY"), "123.45亿元")
        self.assertEqual(market_report.format_market_cap(987_654_321_000, "USD"), "9,876.54亿美元")
        self.assertEqual(market_report.format_market_cap(None, "CNY"), "N/A")
        self.assertEqual(market_report.format_market_cap(100, ""), "")

    def test_group_items_sort_by_market_cap_descending_with_missing_last(self) -> None:
        items = [
            market_report.AssetResult(
                name="QQQ",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=100,
                market_cap_currency="USD",
            ),
            market_report.AssetResult(
                name="QQQM",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=None,
                market_cap_currency="USD",
            ),
            market_report.AssetResult(
                name="标普500ETF SPY",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=300,
                market_cap_currency="USD",
            ),
        ]

        sorted_items = market_report.sorted_group_items(items)

        self.assertEqual([item.name for item in sorted_items], ["标普500ETF SPY", "QQQ", "QQQM"])

    def test_group_items_keep_original_order_when_all_market_caps_missing(self) -> None:
        items = [
            market_report.AssetResult(
                name="纳指ETF华泰柏瑞 513110",
                date="2026-06-18",
                price=1,
                unit="元",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap_currency="CNY",
            ),
            market_report.AssetResult(
                name="纳指ETF易方达 159696",
                date="2026-06-18",
                price=1,
                unit="元",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap_currency="CNY",
            ),
        ]

        sorted_items = market_report.sorted_group_items(items)

        self.assertEqual([item.name for item in sorted_items], ["纳指ETF华泰柏瑞 513110", "纳指ETF易方达 159696"])

    def test_ordered_results_groups_us_by_sp500_nasdaq_then_stocks(self) -> None:
        items = [
            market_report.AssetResult(
                name="QQQ",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=100,
                market_cap_currency="USD",
            ),
            market_report.AssetResult(
                name="苹果 AAPL",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=300,
                market_cap_currency="USD",
            ),
            market_report.AssetResult(
                name="标普500ETF VOO",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=50,
                market_cap_currency="USD",
            ),
            market_report.AssetResult(
                name="QQQM",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=150,
                market_cap_currency="USD",
            ),
            market_report.AssetResult(
                name="英伟达 NVDA",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=400,
                market_cap_currency="USD",
            ),
            market_report.AssetResult(
                name="标普500ETF SPY",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=200,
                market_cap_currency="USD",
            ),
        ]

        ordered = market_report.ordered_results_for_report(items)

        self.assertEqual(
            [item.name for item in ordered],
            ["标普500ETF SPY", "标普500ETF VOO", "QQQM", "QQQ", "英伟达 NVDA", "苹果 AAPL"],
        )

    def test_ordered_results_groups_qdii_by_sp500_then_nasdaq_then_hk(self) -> None:
        items = [
            market_report.AssetResult(
                name="纳指ETF广发 159941",
                date="2026-06-18",
                price=1,
                unit="元",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=100,
                market_cap_currency="CNY",
            ),
            market_report.AssetResult(
                name="标普500ETF南方 513650",
                date="2026-06-18",
                price=1,
                unit="元",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=50,
                market_cap_currency="CNY",
            ),
            market_report.AssetResult(
                name="纳指ETF国泰 513100",
                date="2026-06-18",
                price=1,
                unit="元",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=300,
                market_cap_currency="CNY",
            ),
            market_report.AssetResult(
                name="华夏恒生科技ETF发起式联接(QDII)A 013402",
                date="2026-06-18",
                price=1,
                unit="元",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=500,
                market_cap_currency="CNY",
            ),
            market_report.AssetResult(
                name="标普500ETF博时 513500",
                date="2026-06-18",
                price=1,
                unit="元",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=200,
                market_cap_currency="CNY",
            ),
        ]

        ordered = market_report.ordered_results_for_report(items)

        self.assertEqual(
            [item.name for item in ordered],
            [
                "标普500ETF博时 513500",
                "标普500ETF南方 513650",
                "纳指ETF国泰 513100",
                "纳指ETF广发 159941",
                "华夏恒生科技ETF发起式联接(QDII)A 013402",
            ],
        )

    def test_collect_assets_fetches_all_configured_qdii_symbols(self) -> None:
        qdii_assets = [("159655", "标普500ETF 159655"), ("513650", "标普500ETF 513650")]
        fetched_assets: list[tuple[str, str]] = []

        def fake_fetch_qdii_asset(
            symbol: str,
            name: str,
            spot_rows: dict[str, pd.Series],
        ) -> market_report.AssetResult:
            fetched_assets.append((symbol, name))
            return market_report.AssetResult(
                name=name,
                date="2026-06-18",
                price=1.0,
                unit="元",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
            )

        with (
            patch.object(market_report, "QDII_ETF_ASSETS", qdii_assets),
            patch.object(market_report, "QDII_OPEN_FUND_ASSETS", [], create=True),
            patch.object(market_report, "GOLD_FUND_ASSETS", [], create=True),
            patch.object(market_report, "fetch_us_stock_daily", return_value=pd.Series(dtype=float)),
            patch.object(market_report, "fetch_sge_spot_history", return_value=pd.Series(dtype=float)),
            patch.object(market_report, "fetch_foreign_futures_daily", return_value=pd.Series(dtype=float)),
            patch.object(market_report, "fetch_lithium_futures_main", return_value=pd.Series(dtype=float)),
            patch.object(market_report, "fetch_us_market_cap_rows", return_value={}, create=True),
            patch.object(market_report, "fetch_qdii_spot_rows", return_value={}) as fetch_spot_rows,
            patch.object(market_report, "fetch_qdii_asset", side_effect=fake_fetch_qdii_asset),
            patch.object(market_report, "fetch_smm_battery_lithium_carbonate", side_effect=RuntimeError("skip")),
            patch.object(market_report, "fetch_smm_new_energy_product", side_effect=RuntimeError("skip")),
        ):
            results = market_report.collect_assets()

        fetch_spot_rows.assert_called_once_with({"159655", "513650"})
        self.assertEqual(fetched_assets, qdii_assets)
        self.assertTrue(any(result.name == "标普500ETF 159655" for result in results))

    def test_collect_assets_fetches_gold_and_qdii_open_funds(self) -> None:
        gold_fund_assets = [("000216", "华安黄金ETF联接A 000216")]
        qdii_open_fund_assets = [("013402", "华夏恒生科技ETF发起式联接(QDII)A 013402")]
        fetched_assets: list[tuple[str, str]] = []

        def fake_fetch_open_fund_asset(symbol: str, name: str) -> market_report.AssetResult:
            fetched_assets.append((symbol, name))
            return market_report.AssetResult(
                name=name,
                date="2026-06-18",
                price=1.0,
                unit="元",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=1_000_000_000,
                market_cap_currency="CNY",
            )

        with (
            patch.object(market_report, "GOLD_FUND_ASSETS", gold_fund_assets, create=True),
            patch.object(market_report, "QDII_ETF_ASSETS", []),
            patch.object(market_report, "QDII_OPEN_FUND_ASSETS", qdii_open_fund_assets, create=True),
            patch.object(market_report, "fetch_us_stock_daily", return_value=pd.Series(dtype=float)),
            patch.object(market_report, "fetch_sge_spot_history", return_value=pd.Series(dtype=float)),
            patch.object(market_report, "fetch_foreign_futures_daily", return_value=pd.Series(dtype=float)),
            patch.object(market_report, "fetch_lithium_futures_main", return_value=pd.Series(dtype=float)),
            patch.object(market_report, "fetch_us_market_cap_rows", return_value={}, create=True),
            patch.object(market_report, "fetch_qdii_spot_rows", return_value={}) as fetch_spot_rows,
            patch.object(market_report, "fetch_open_fund_asset", side_effect=fake_fetch_open_fund_asset, create=True),
            patch.object(market_report, "fetch_smm_battery_lithium_carbonate", side_effect=RuntimeError("skip")),
            patch.object(market_report, "fetch_smm_new_energy_product", side_effect=RuntimeError("skip")),
        ):
            market_report.collect_assets()

        fetch_spot_rows.assert_called_once_with(set())
        self.assertEqual(fetched_assets, gold_fund_assets + qdii_open_fund_assets)

    def test_fetch_open_fund_asset_uses_nav_series_and_metadata(self) -> None:
        series = pd.Series(
            [1.0, 1.2],
            index=pd.to_datetime(["2026-06-17", "2026-06-18"]),
        )
        fetcher = getattr(market_report, "fetch_open_fund_asset", None)
        self.assertIsNotNone(fetcher)

        with (
            patch.object(market_report, "fetch_open_fund_nav_series", return_value=series, create=True),
            patch.object(
                market_report,
                "fetch_open_fund_metadata",
                return_value=("华安黄金ETF联接A 000216", 12_345_000_000),
                create=True,
            ),
        ):
            result = fetcher("000216", "华安黄金ETF联接A 000216")

        self.assertEqual(result.name, "华安黄金ETF联接A 000216")
        self.assertEqual(result.price, 1.2)
        self.assertEqual(result.market_cap, 12_345_000_000)
        self.assertEqual(result.market_cap_currency, "CNY")

    def test_fetch_open_fund_metadata_uses_detected_html_encoding(self) -> None:
        html = """
        <html>
          <head><title>华安黄金易(ETF联接)A(000216)基金净值</title></head>
          <body>规模：119.61亿元（2026-03-31）</body>
        </html>
        """

        with patch.object(market_report.requests, "get", return_value=EncodedHtmlResponse(html)):
            name, market_cap = market_report.fetch_open_fund_metadata("000216", "fallback 000216")

        self.assertEqual(name, "华安黄金易(ETF联接)A 000216")
        self.assertEqual(market_cap, 11_961_000_000)

    def test_fetch_us_market_cap_rows_queries_targeted_eastmoney_secids(self) -> None:
        response = FakeResponse(
            json_data={
                "data": {
                    "diff": [
                        {"f12": "QQQ", "f20": 300_000_000_000},
                        {"f12": "NVDA", "f20": 4_000_000_000_000},
                        {"f12": "OTHER", "f20": 10},
                    ]
                }
            }
        )

        with patch.object(market_report.requests, "get", return_value=response) as get:
            caps = market_report.fetch_us_market_cap_rows({"QQQ", "NVDA"})

        self.assertEqual(caps, {"QQQ": 300_000_000_000.0, "NVDA": 4_000_000_000_000.0})
        secids = get.call_args.kwargs["params"]["secids"]
        self.assertIn("105.QQQ", secids)
        self.assertIn("106.QQQ", secids)
        self.assertIn("107.QQQ", secids)

    def test_qdii_asset_uses_real_name_from_spot_row(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "premium.csv"
            spot_rows = {
                "159612": pd.Series(
                    {
                        "名称": "标普500ETF国泰",
                        "基金折价率": -2.5,
                        "数据日期": "2026-06-18",
                    }
                )
            }
            price_series = pd.Series([1.0], index=[pd.Timestamp("2026-06-18")])
            nav_series = pd.Series([0.98], index=[pd.Timestamp("2026-06-18")])

            with (
                patch.object(market_report, "fetch_cn_etf_daily", return_value=price_series),
                patch.object(market_report, "fetch_qdii_nav_series", return_value=nav_series),
                patch.object(market_report, "qdii_premium_cache_path", return_value=cache_path),
            ):
                result = market_report.fetch_qdii_asset("159612", "标普500ETF 159612", spot_rows)

        self.assertEqual(result.name, "标普500ETF国泰 159612")
        self.assertTrue(any("159612" in name for name in market_report.QDII_NAMES))

    def test_qdii_asset_sets_market_cap_from_spot_row(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "premium.csv"
            spot_rows = {
                "159612": pd.Series(
                    {
                        "名称": "标普500ETF国泰",
                        "基金折价率": -2.5,
                        "数据日期": "2026-06-18",
                        "总市值": 12_345_000_000,
                    }
                )
            }
            price_series = pd.Series([1.0], index=[pd.Timestamp("2026-06-18")])
            nav_series = pd.Series([0.98], index=[pd.Timestamp("2026-06-18")])

            with (
                patch.object(market_report, "fetch_cn_etf_daily", return_value=price_series),
                patch.object(market_report, "fetch_qdii_nav_series", return_value=nav_series),
                patch.object(market_report, "qdii_premium_cache_path", return_value=cache_path),
            ):
                result = market_report.fetch_qdii_asset("159612", "标普500ETF 159612", spot_rows)

        self.assertEqual(result.market_cap, 12_345_000_000)
        self.assertEqual(result.market_cap_currency, "CNY")

    def test_render_report_generated_time_has_no_trailing_whitespace(self) -> None:
        report = market_report.render_report([])
        generated_line = next(line for line in report.splitlines() if line.startswith("生成时间："))

        self.assertEqual(generated_line, generated_line.rstrip())

    def test_render_report_includes_market_cap_for_stocks_and_funds(self) -> None:
        results = [
            market_report.AssetResult(
                name="QQQ",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=300_000_000_000,
                market_cap_currency="USD",
            ),
            market_report.AssetResult(
                name="黄金现货 Au99.99",
                date="2026-06-18",
                price=800,
                unit="元/克",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
            ),
        ]

        report = market_report.render_report(results)

        self.assertTrue(any(line.startswith("| 标的 | 日期 | 最新价 | 总市值 |") for line in report.splitlines()))
        self.assertIn("| QQQ | 2026-06-18 | 1.00 USD | 3,000.00亿美元 |", report)
        self.assertIn("| 黄金现货 Au99.99 | 2026-06-18 | 800.00 元/克 |  |", report)

    def test_render_feishu_card_sorts_group_items_by_market_cap(self) -> None:
        results = [
            market_report.AssetResult(
                name="QQQ",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=100,
                market_cap_currency="USD",
            ),
            market_report.AssetResult(
                name="标普500ETF SPY",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=300,
                market_cap_currency="USD",
            ),
        ]

        card = market_report.render_feishu_card(results)
        contents = [
            element["text"]["content"]
            for element in card["elements"]
            if element.get("tag") == "div" and element.get("text", {}).get("tag") == "lark_md"
        ]

        self.assertLess(
            next(index for index, content in enumerate(contents) if "标普500ETF SPY" in content),
            next(index for index, content in enumerate(contents) if "QQQ" in content),
        )
        self.assertTrue(any("总市值 0.00亿美元" in content for content in contents if "标普500ETF SPY" in content))

    def test_render_feishu_card_includes_ordered_subsection_headers(self) -> None:
        results = [
            market_report.AssetResult(
                name="QQQ",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=100,
                market_cap_currency="USD",
            ),
            market_report.AssetResult(
                name="英伟达 NVDA",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=300,
                market_cap_currency="USD",
            ),
            market_report.AssetResult(
                name="标普500ETF SPY",
                date="2026-06-18",
                price=1,
                unit="USD",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=200,
                market_cap_currency="USD",
            ),
            market_report.AssetResult(
                name="纳指ETF广发 159941",
                date="2026-06-18",
                price=1,
                unit="元",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=100,
                market_cap_currency="CNY",
            ),
            market_report.AssetResult(
                name="标普500ETF博时 513500",
                date="2026-06-18",
                price=1,
                unit="元",
                source="test",
                changes={label: None for label, _ in market_report.PERIODS},
                market_cap=200,
                market_cap_currency="CNY",
            ),
        ]

        card = market_report.render_feishu_card(results)
        contents = [
            element["text"]["content"]
            for element in card["elements"]
            if element.get("tag") == "div" and element.get("text", {}).get("tag") == "lark_md"
        ]

        expected_headers = ["**美股**", "**标普**", "**纳指**", "**个股**", "**中国QDII**", "**标普**", "**纳指**"]
        header_positions: list[int] = []
        cursor = 0
        for header in expected_headers:
            position = next(index for index in range(cursor, len(contents)) if contents[index] == header)
            header_positions.append(position)
            cursor = position + 1

        self.assertEqual(header_positions, sorted(header_positions))

    def test_smm_battery_missing_product_uses_existing_cache_and_notes_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "smm.csv"
            cache_path.write_text("date,close\n2026-06-18,167250\n", encoding="utf-8")
            response = FakeResponse(
                smm_page_with_products(
                    [{"product_id": "another-product", "renew_date": "2026-06-19", "average": 1}]
                )
            )

            with (
                patch.object(market_report, "SMM_CACHE", cache_path),
                patch.object(market_report.requests, "get", return_value=response),
            ):
                series, note = market_report.fetch_smm_battery_lithium_carbonate()

        self.assertEqual(float(series.iloc[-1]), 167250.0)
        self.assertIn("使用本地缓存", note)
        self.assertIn(market_report.SMM_PRODUCT_ID, note)

    def test_smm_battery_missing_product_without_cache_raises(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "smm.csv"
            response = FakeResponse(
                smm_page_with_products(
                    [{"product_id": "another-product", "renew_date": "2026-06-19", "average": 1}]
                )
            )

            with (
                patch.object(market_report, "SMM_CACHE", cache_path),
                patch.object(market_report.requests, "get", return_value=response),
            ):
                with self.assertRaisesRegex(RuntimeError, market_report.SMM_PRODUCT_ID):
                    market_report.fetch_smm_battery_lithium_carbonate()

    def test_qdii_nav_refresh_starts_from_cached_latest_date(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "qdii_nav_TEST.csv"
            cache_path.write_text("date,close\n2026-06-17,1.5\n", encoding="utf-8")
            fetch_records = Mock(
                return_value=pd.DataFrame(
                    [{"date": "2026-06-18", "close": "1.6"}],
                    columns=["date", "close"],
                )
            )

            with (
                patch.object(market_report, "qdii_nav_cache_path", return_value=cache_path),
                patch.object(market_report, "fetch_eastmoney_qdii_nav_records", fetch_records),
            ):
                series = market_report.fetch_qdii_nav_series("TEST")

        self.assertEqual(fetch_records.call_args.kwargs["start_date"], "2026-06-17")
        self.assertIn(pd.Timestamp("2026-06-18"), series.index)
        self.assertEqual(float(series.loc[pd.Timestamp("2026-06-18")]), 1.6)

    def test_post_webhooks_attempts_slack_when_feishu_webhook_fails(self) -> None:
        responses = [
            FakeResponse(status_error=RuntimeError("feishu failed")),
            FakeResponse(),
        ]
        post = Mock(side_effect=responses)

        with (
            patch.dict(
                market_report.os.environ,
                {
                    "FEISHU_BOT_WEBHOOK_URL": "https://feishu.example",
                    "SLACK_WEBHOOK_URL": "https://slack.example",
                },
                clear=True,
            ),
            patch.object(market_report.requests, "post", post),
        ):
            with self.assertRaisesRegex(RuntimeError, "feishu webhook"):
                market_report.post_webhooks("hello")

        self.assertEqual(post.call_count, 2)

    def test_send_feishu_includes_lark_cli_stderr_when_command_fails(self) -> None:
        failure = market_report.subprocess.CalledProcessError(
            returncode=2,
            cmd=["lark-cli"],
            output="stdout detail",
            stderr="stderr detail",
        )
        with (
            patch.dict(
                market_report.os.environ,
                {
                    "FEISHU_REPORT_USER_ID": "ou_test",
                    "FEISHU_REPORT_FORMAT": "markdown",
                },
                clear=True,
            ),
            patch.object(market_report.subprocess, "run", side_effect=failure),
        ):
            with self.assertRaisesRegex(RuntimeError, "stderr detail"):
                market_report.send_feishu("# report", "2026-06-30", [])

    def test_main_returns_nonzero_when_configured_feishu_delivery_fails(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            reports_dir = Path(temp_dir)
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
                patch.object(market_report, "REPORTS_DIR", reports_dir),
                patch.object(market_report, "collect_assets", return_value=[]),
                patch.object(market_report, "render_report", return_value="# report\n"),
                patch.dict(market_report.os.environ, {"FEISHU_REPORT_USER_ID": "ou_test"}, clear=True),
                patch.object(market_report, "send_feishu", side_effect=RuntimeError("lark-cli failed")) as send_feishu,
            ):
                exit_code = market_report.main()

            latest_report_exists = (reports_dir / "latest.md").exists()
            metadata = json.loads((reports_dir / "latest.run.json").read_text(encoding="utf-8"))

        self.assertEqual(exit_code, 1)
        self.assertTrue(latest_report_exists)
        send_feishu.assert_called_once()
        self.assertEqual(metadata["exit_code"], 1)
        self.assertTrue(any(item["channel"] == "feishu" and not item["ok"] for item in metadata["delivery"]))

    def test_main_no_send_writes_report_without_delivery(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            reports_dir = Path(temp_dir)
            stdout = io.StringIO()
            with (
                contextlib.redirect_stdout(stdout),
                patch.object(market_report, "REPORTS_DIR", reports_dir),
                patch.object(market_report, "collect_assets", return_value=[]),
                patch.object(market_report, "render_report", return_value="# report\n"),
                patch.object(market_report, "deliver_report") as deliver_report,
            ):
                exit_code = market_report.main(["--no-send"])

            metadata = json.loads((reports_dir / "latest.run.json").read_text(encoding="utf-8"))

        self.assertEqual(exit_code, 0)
        deliver_report.assert_not_called()
        self.assertEqual(metadata["delivery"][0]["channel"], "delivery")
        self.assertIn("skipped", metadata["delivery"][0]["message"])

    def test_health_check_accepts_expected_launchd_plist(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir) / "market_daily_report"
            base_dir.mkdir()
            (base_dir / "VERSION").write_text(market_report.PROJECT_VERSION + "\n", encoding="utf-8")
            (base_dir / "run_daily_report.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            plist_path = Path(temp_dir) / "com.codex.market-daily-report.plist"
            plist_path.write_bytes(
                plistlib.dumps(
                    {
                        "Label": "com.codex.market-daily-report",
                        "ProgramArguments": [str(base_dir / "run_daily_report.sh")],
                        "WorkingDirectory": str(base_dir),
                        "StartCalendarInterval": {"Hour": 9, "Minute": 0},
                        "EnvironmentVariables": {
                            "FEISHU_REPORT_FORMAT": "image",
                            "FEISHU_REPORT_SEND_AS": "bot",
                            "FEISHU_REPORT_USER_ID": "ou_test",
                        },
                    }
                )
            )

            result = market_report.check_launchd_health(plist_path)

        self.assertTrue(result.ok, result.messages)

    def test_health_check_rejects_wrong_schedule(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = Path(temp_dir) / "market_daily_report"
            base_dir.mkdir()
            (base_dir / "VERSION").write_text(market_report.PROJECT_VERSION + "\n", encoding="utf-8")
            (base_dir / "run_daily_report.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            plist_path = Path(temp_dir) / "com.codex.market-daily-report.plist"
            plist_path.write_bytes(
                plistlib.dumps(
                    {
                        "Label": "com.codex.market-daily-report",
                        "ProgramArguments": [str(base_dir / "run_daily_report.sh")],
                        "WorkingDirectory": str(base_dir),
                        "StartCalendarInterval": {"Hour": 10, "Minute": 0},
                        "EnvironmentVariables": {"FEISHU_REPORT_USER_ID": "ou_test"},
                    }
                )
            )

            result = market_report.check_launchd_health(plist_path)

        self.assertFalse(result.ok)
        self.assertTrue(any("9:00" in message for message in result.messages))

    def test_assess_data_quality_flags_stale_missing_and_cached_data(self) -> None:
        issues = market_report.assess_data_quality(
            [
                market_report.AssetResult(
                    name="英伟达 NVDA",
                    date="2026-06-01",
                    price=None,
                    unit="USD",
                    source="test",
                    changes={"1日": 25.0},
                    note="使用本地缓存",
                    market_cap_currency="USD",
                )
            ],
            as_of=pd.Timestamp("2026-06-30"),
        )

        messages = [issue.message for issue in issues]
        self.assertTrue(any("缺少最新价" in message for message in messages))
        self.assertTrue(any("数据可能过旧" in message for message in messages))
        self.assertTrue(any("本地缓存" in message for message in messages))
        self.assertTrue(any("涨跌幅异常" in message for message in messages))

    def test_assess_data_quality_does_not_flag_ordinary_long_term_moves(self) -> None:
        issues = market_report.assess_data_quality(
            [
                market_report.AssetResult(
                    name="QQQ",
                    date="2026-06-29",
                    price=1,
                    unit="USD",
                    source="test",
                    changes={"1年": 25.0},
                )
            ],
            as_of=pd.Timestamp("2026-06-30"),
        )

        self.assertFalse(any(issue.code == "extreme_change" for issue in issues))

    def test_assess_data_quality_does_not_flag_history_cache_explanation_as_fallback(self) -> None:
        issues = market_report.assess_data_quality(
            [
                market_report.AssetResult(
                    name="SMM电池级碳酸锂现货",
                    date="2026-06-30",
                    price=1,
                    unit="元/吨",
                    source="SMM",
                    changes={},
                    note="历史涨跌幅依赖本地每日缓存，首次运行时历史周期会显示为 N/A。",
                )
            ],
            as_of=pd.Timestamp("2026-06-30"),
        )

        self.assertFalse(any(issue.code == "cache_fallback" for issue in issues))

    def test_qdii_asset_warns_when_spot_premium_disagrees_with_price_nav(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_path = Path(temp_dir) / "premium.csv"
            spot_rows = {
                "159612": pd.Series(
                    {
                        "名称": "标普500ETF国泰",
                        "基金折价率": -5.0,
                        "数据日期": "2026-06-18",
                    }
                )
            }
            price_series = pd.Series([1.0], index=[pd.Timestamp("2026-06-18")])
            nav_series = pd.Series([0.98], index=[pd.Timestamp("2026-06-18")])

            with (
                patch.object(market_report, "fetch_cn_etf_daily", return_value=price_series),
                patch.object(market_report, "fetch_qdii_nav_series", return_value=nav_series),
                patch.object(market_report, "qdii_premium_cache_path", return_value=cache_path),
            ):
                result = market_report.fetch_qdii_asset("159612", "标普500ETF 159612", spot_rows)

        self.assertTrue(any("溢价率交叉校验差异" in warning for warning in result.quality_warnings))


if __name__ == "__main__":
    unittest.main()

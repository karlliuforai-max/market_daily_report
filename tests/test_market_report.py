import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd

import market_report


class FakeResponse:
    def __init__(self, text: str = "", status_error: Exception | None = None) -> None:
        self.text = text
        self.status_error = status_error

    def raise_for_status(self) -> None:
        if self.status_error:
            raise self.status_error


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

    def test_qdii_config_includes_requested_nasdaq100_etfs(self) -> None:
        requested_symbols = {"159941", "513870", "159660", "513390"}
        configured_symbols = {symbol for symbol, _ in market_report.QDII_ASSETS}

        self.assertTrue(requested_symbols.issubset(configured_symbols))
        for symbol, name in market_report.QDII_ASSETS:
            self.assertIn(symbol, name)
            self.assertIn(name, market_report.QDII_NAMES)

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
            patch.object(market_report, "QDII_ASSETS", qdii_assets),
            patch.object(market_report, "fetch_us_stock_daily", return_value=pd.Series(dtype=float)),
            patch.object(market_report, "fetch_sge_spot_history", return_value=pd.Series(dtype=float)),
            patch.object(market_report, "fetch_foreign_futures_daily", return_value=pd.Series(dtype=float)),
            patch.object(market_report, "fetch_lithium_futures_main", return_value=pd.Series(dtype=float)),
            patch.object(market_report, "fetch_qdii_spot_rows", return_value={}) as fetch_spot_rows,
            patch.object(market_report, "fetch_qdii_asset", side_effect=fake_fetch_qdii_asset),
            patch.object(market_report, "fetch_smm_battery_lithium_carbonate", side_effect=RuntimeError("skip")),
            patch.object(market_report, "fetch_smm_new_energy_product", side_effect=RuntimeError("skip")),
        ):
            results = market_report.collect_assets()

        fetch_spot_rows.assert_called_once_with({"159655", "513650"})
        self.assertEqual(fetched_assets, qdii_assets)
        self.assertTrue(any(result.name == "标普500ETF 159655" for result in results))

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

    def test_render_report_generated_time_has_no_trailing_whitespace(self) -> None:
        report = market_report.render_report([])
        generated_line = next(line for line in report.splitlines() if line.startswith("生成时间："))

        self.assertEqual(generated_line, generated_line.rstrip())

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

    def test_main_keeps_report_when_delivery_fails(self) -> None:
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
                patch.object(market_report, "post_webhooks", side_effect=RuntimeError("webhook failed")),
                patch.object(market_report, "send_feishu") as send_feishu,
            ):
                exit_code = market_report.main()

            latest_report_exists = (reports_dir / "latest.md").exists()

        self.assertEqual(exit_code, 0)
        self.assertTrue(latest_report_exists)
        send_feishu.assert_called_once()


if __name__ == "__main__":
    unittest.main()

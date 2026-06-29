# Changelog

## 0.2.0 - 2026-06-29

- Added QDII monitoring for S&P 500 and Nasdaq-related ETFs: 159655, 159612, 513500, 513650, 159941, 513870, 159660, and 513390.
- Resolved QDII display names from live market data, with static names retained as fallbacks.
- Added QDII NAV/premium caches for the expanded ETF set.
- Added unit tests for cache fallback behavior, QDII configuration, delivery error isolation, version metadata, and report formatting.
- Added `requirements.txt` and improved README setup, test, deployment, and delivery notes.
- Made report delivery resilient so a push failure does not prevent Markdown report generation.
- Cleaned obsolete preview/test report images from the repository.

## 0.1.0 - 2026-06-19

- Initial daily market report generator.
- Added Markdown report output, PNG image rendering, and optional Feishu/Slack delivery.
- Added market data coverage for US ETFs/stocks, gold, lithium futures, SMM lithium prices, and initial QDII premium tracking.

# 开发文档

## 项目状态

当前版本：`0.4.0`

本项目是一个纯 Python 的每日市场价格日报自动化工具。运行时不依赖大模型；日报由 `market_report.py` 根据公开市场数据源和本地 CSV 缓存自动生成，并渲染为 Markdown 与 PNG 图片。

当前实现支持：

- 美股及美股 ETF：QQQ、QQQM、SPY、VOO、NVDA、AAPL、GOOGL、SPCX。
- 黄金：Au99.99、AUUSDO/XAU，以及华安黄金ETF联接A 000216。
- 锂矿锂盐：LC0 期货、SMM 电池级碳酸锂，以及两个 SMM 锂辉石产品。
- QDII 溢价率跟踪：513110、159696、159501、159660、513870、159941、513100、159655、159612、513500、513650。
- QDII 港股基金净值跟踪：华夏恒生科技ETF发起式联接(QDII)A 013402、工银港股红利ETF联接A 024247。
- 股票/基金类资产展示总市值；美股按“标普、纳指、个股”分组，QDII 按“标普、纳指、港股”分组，并只在子板块内按总市值排序。
- 通过 `lark-cli` 推送飞书图片消息，并支持可选的飞书/Slack webhook 文本推送；飞书主通道失败会让运行返回非零。
- 支持 `--no-send` 本地生成和 `--health-check` 部署健康检查。
- 本地单元测试覆盖缓存回退、QDII 命名与清单、严格投递、健康检查、数据质量、版本元数据、报表格式和市值排序。

## 仓库结构

- `market_report.py`：主程序，包含数据抓取、缓存处理、报表渲染、图片渲染和推送逻辑。
- `run_daily_report.sh`：本地手动运行和定时任务共用的 shell 入口。
- `com.codex.market-daily-report.plist`：macOS launchd 定时任务参考配置。
- `data/`：持久化市场数据缓存，历史涨跌幅、开放式基金净值和 QDII 溢价率计算依赖这些文件，应保留。
- `reports/`：生成的日报和运行元数据。正式日报使用 `YYYY-MM-DD.md` 和 `YYYY-MM-DD.png`，`latest.md` 指向最新 Markdown 报告；运行元数据使用 `YYYY-MM-DD.run.json` 和 `latest.run.json`。
- `tests/`：本地单元测试。
- `requirements.txt`：Python 运行依赖。
- `VERSION`：当前项目版本号的单一来源。
- `CHANGELOG.md`：版本变更记录。

## 清理策略

保留：

- `data/*.csv`，因为 SMM、开放式基金和 QDII 历史计算依赖这些缓存。
- `reports/YYYY-MM-DD.md`、`reports/YYYY-MM-DD.png` 和 `reports/latest.md`，因为它们是正式生成的日报。
- 源码、测试、文档、版本文件、调度脚本和运行脚本。

清理或忽略：

- `reports/preview*.png` 和 `reports/test*.png`，这些是过时的设计预览或测试图片。
- `__pycache__/`、`*.pyc`、`.venv/`、`.codegraph/` 和 `logs/`，这些是本地生成产物。

## 版本管理

采用语义化版本：

- Patch：文档、清理、小型内部修复，不改变运行行为。
- Minor：新增监控资产、新增报表板块、新增推送方式，或有明确行为变化。
- Major：不兼容的 CLI、配置或数据格式变化。

修改行为时请同步处理：

1. 更新 `VERSION`。
2. 在 `CHANGELOG.md` 新增版本记录。
3. 新增或更新单元测试。
4. 推送或部署前运行本地验证命令。

## 本地开发

安装依赖：

```bash
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
```

运行测试：

```bash
./.venv/bin/python -m unittest discover -v
```

运行语法检查：

```bash
./.venv/bin/python -m py_compile market_report.py tests/test_market_report.py
```

只生成本地报告、不发送：

```bash
./.venv/bin/python market_report.py --no-send
```

检查 launchd 部署健康状态：

```bash
./.venv/bin/python market_report.py --health-check
```

手动运行真实日报：

```bash
FEISHU_REPORT_SEND_AS=bot \
FEISHU_REPORT_FORMAT=image \
FEISHU_REPORT_USER_ID=<open_id> \
./run_daily_report.sh
```

真实运行会访问外部数据源，并可能发送飞书消息。日常开发优先使用测试命令。

## 运行数据流

1. `collect_assets()` 从 akshare、SMM、新浪和东方财富获取资产数据。
2. 美股资产总市值优先通过东方财富美股定向行情接口读取；未命中的 ETF 显示为 `N/A`。
3. QDII ETF 使用实时行情行获取当前溢价率、总市值和实时显示名称。
4. QDII ETF 单位净值历史缓存到 `data/qdii_nav_*.csv`。
5. QDII ETF 溢价率历史缓存到 `data/qdii_premium_*.csv`。
6. 黄金基金和 QDII 港股开放式基金使用东方财富基金净值接口，净值历史缓存到 `data/fund_nav_*.csv`，名称和规模优先从天天基金页面解析。
7. SMM 产品价格缓存到 `data/smm_*.csv`。
8. 报表渲染器会先按固定子板块顺序分组，再在各子板块内按总市值排序；缺失市值的资产排在对应子板块后面。
9. `assess_data_quality()` 生成数据质量摘要。
10. `render_report()` 写出 Markdown 报告。
11. `render_report_image()` 写出 PNG 图片。
12. `deliver_report()` 尝试 webhook 和飞书推送；飞书主通道失败会返回非零，但本地报告会先保留。
13. `write_run_metadata()` 写出当日和 latest 运行元数据。

## 部署说明

macOS 可以参考 `com.codex.market-daily-report.plist` 配置 launchd。加载前需要替换其中的路径、`HOME` 和 `FEISHU_REPORT_USER_ID` 占位值。

Linux 服务器建议使用 `cron` 或 `systemd` timer。只要 Python 依赖、字体、外网访问和 `lark-cli` 配置正确，本项目可以在服务器上独立自动运行。

Linux 服务器应安装中文字体，例如 Noto CJK 或 Source Han Sans，保证图片日报可以正确显示中文名称。

## 当前限制

- `market_report.py` 仍是单文件主模块，可以运行，但后续拆分为数据源、缓存、计算、渲染和推送模块会更易维护。
- 数据源依赖公开接口，响应字段和限流策略可能变化。
- QDII ETF 显示名称优先从东方财富实时行情解析；开放式基金名称优先从天天基金页面解析；静态清单名称作为兜底。
- 总市值依赖东方财富实时行情字段；如果资产缺失或字段不可用，会显示 `N/A`。
- PNG 图片布局是固定宽度，当前主要按现有日报规模优化。
- 监控资产仍写在 Python 常量里，暂未迁移到结构化配置文件。

## 后续优化方向

- 将 `market_report.py` 拆成更聚焦的模块：数据源、缓存、计算、渲染和推送。
- 将资产清单迁移到 YAML/JSON 配置文件，并增加配置校验。
- 增加 `--version` CLI 参数。
- 给外部数据请求增加统一重试和退避封装。
- 增加 Markdown 快照测试和图片元数据测试。
- 增加 Linux 的 cron 和 systemd 部署模板。
- 增加独立监控脚本，定期检查当天报告是否已成功发送。

# Daily Market Report

当前版本：`0.4.0`。版本记录见 `CHANGELOG.md`，开发与维护说明见 `docs/DEVELOPMENT.md`。

每天上午 9:00 生成市场价格报告，覆盖：

- QQQ
- QQQM
- 标普500ETF：SPY、VOO
- 个股/私募市场跟踪：NVDA、AAPL、GOOGL、SPCX
- 中国 QDII：纳指ETF华泰柏瑞 513110、纳指ETF易方达 159696、纳指ETF嘉实 159501、纳指ETF汇添富 159660、纳指ETF富国 513870、纳指ETF广发 159941、纳指ETF国泰 513100、标普500ETF华夏 159655、标普500ETF国泰 159612、标普500ETF博时 513500、标普500ETF南方 513650，并展示溢价率；港股开放式基金包括华夏恒生科技ETF发起式联接(QDII)A 013402、工银港股红利ETF联接A 024247
- 黄金现货：Au99.99；黄金基金：华安黄金ETF联接A 000216
- 伦敦金现：AUUSDO，数据源映射为 XAU
- 碳酸锂期货主连：LC0
- SMM 电池级碳酸锂现货
- SMM 锂辉石原矿(CIF中国)(周)：取 Li2O:1.2%-1.5% 区间低值，并按 USDCNY 换算成人民币
- SMM 锂辉石(中国现货)：取 Li2O:5%-5.5% 区间低值

报告输出到 `reports/YYYY-MM-DD.md` 和 `reports/latest.md`，每次运行的版本、数据质量和投递状态会写入 `reports/YYYY-MM-DD.run.json` 与 `reports/latest.run.json`。

股票/基金类资产会展示总市值。美股板块按“标普、纳指、个股”分组，中国 QDII 按“标普、纳指、港股”分组；排序只在各子板块内按总市值降序进行。黄金、碳酸锂、锂辉石等商品报价不展示总市值。

## 数据源

- 新浪财经，通过 akshare：QQQ、QQQM、SPY、VOO、NVDA、AAPL、GOOGL、SPCX
- 东方财富美股定向行情接口：美股总市值；未命中的美股 ETF 会显示为 `N/A`
- 新浪/东方财富，通过 akshare：513110、159696、159501、159660、513870、159941、513100、159655、159612、513500、513650 场内价格与总市值
- 东方财富基金净值接口：513110、159696、159501、159660、513870、159941、513100、159655、159612、513500、513650 历史单位净值，用于回填历史溢价率
- 东方财富基金净值和天天基金页面：000216、013402、024247 的单位净值、基金名称和基金规模
- 上海黄金交易所，通过 akshare：Au99.99 黄金现货
- 新浪外盘，通过 akshare：XAU，报告中标注为 AUUSDO
- 新浪期货，通过 akshare：LC0 碳酸锂连续合约
- SMM 公开页面：电池级碳酸锂现货，产品 ID `201102250059`
- SMM 新能源价格页：锂辉石原矿(CIF中国)(周) 1.2%-1.5%，产品 ID `202304170001`
- SMM 新能源价格页：锂辉石(中国现货) 5%-5.5%，产品 ID `202309260001`

脚本会把 SMM 每日现货价格缓存到 `data/smm_battery_lithium_carbonate.csv`，把 QDII ETF 净值/溢价率缓存到 `data/qdii_*.csv`，并把开放式基金净值缓存到 `data/fund_nav_*.csv`。后续用本地缓存计算 1 日、7 日、15 日、30 日、3 个月、半年、1 年涨跌幅。首次运行时部分历史周期可能显示为 `N/A`。

QDII 净值刷新会从本地缓存的最新日期开始增量拉取，避免每天全量回放历史数据。

## 环境准备

```bash
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
```

飞书图片推送还需要本机可执行的 `lark-cli`，脚本会优先使用 `PATH` 中的 `lark-cli`，否则回退到 `/usr/local/bin/lark-cli`。

macOS 定时任务可参考 `com.codex.market-daily-report.plist`，加载前需要替换其中的路径、`HOME` 和 `FEISHU_REPORT_USER_ID` 占位值。

## 手动运行

```bash
./run_daily_report.sh
```

只生成本地报告、不发送：

```bash
./.venv/bin/python market_report.py --no-send
```

检查 launchd 触发时间、部署路径、版本和飞书目标：

```bash
./.venv/bin/python market_report.py --health-check
```

## 本地测试

```bash
./.venv/bin/python -m unittest discover -v
```

## 可选推送

设置环境变量后，脚本会额外推送文本：

- `FEISHU_BOT_WEBHOOK_URL`
- `SLACK_WEBHOOK_URL`

当前定时任务默认使用飞书机器人身份发送图片消息给 `FEISHU_REPORT_USER_ID`。完整 Markdown 报告会保存在 `reports/latest.md`，当天报告保存在 `reports/YYYY-MM-DD.md`。

可选飞书变量：

- `FEISHU_REPORT_USER_ID`
- `FEISHU_REPORT_CHAT_ID`
- `FEISHU_REPORT_SEND_AS`
- `FEISHU_REPORT_FORMAT`：`image`、`card` 或 `markdown`

Markdown 报告会先落盘；如果已配置飞书接收目标但发送失败，本次运行会返回非零退出码，并把失败原因写入标准错误日志和运行元数据。webhook 是辅助通道，不会掩盖飞书主通道失败。

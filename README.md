# Daily Market Report

每天上午 10:00 生成市场价格报告，覆盖：

- QQQ
- 标普500ETF：默认 SPY
- 黄金现货：Au99.99
- 伦敦金现：AUUSDO，数据源映射为 XAU
- 碳酸锂期货主连：LC0
- SMM 电池级碳酸锂现货
- SMM 锂辉石原矿(CIF中国)(周)：取 Li2O:1.2%-1.5% 区间低值，并按 USDCNY 换算成人民币
- SMM 锂辉石(中国现货)：取 Li2O:5%-5.5% 区间低值

报告输出到 `reports/YYYY-MM-DD.md` 和 `reports/latest.md`。

## 数据源

- 新浪财经，通过 akshare：QQQ、SPY
- 上海黄金交易所，通过 akshare：Au99.99 黄金现货
- 新浪外盘，通过 akshare：XAU，报告中标注为 AUUSDO
- 新浪期货，通过 akshare：LC0 碳酸锂连续合约
- SMM 公开页面：电池级碳酸锂现货，产品 ID `201102250059`
- SMM 新能源价格页：锂辉石原矿(CIF中国)(周) 1.2%-1.5%，产品 ID `202304170001`
- SMM 新能源价格页：锂辉石(中国现货) 5%-5.5%，产品 ID `202309260001`

脚本会把 SMM 每日现货价格缓存到 `data/smm_battery_lithium_carbonate.csv`，后续用本地缓存计算 1 日、7 日、15 日、30 日、3 个月、半年、1 年涨跌幅。首次运行时 SMM 历史周期可能显示为 `N/A`。

## 手动运行

```bash
./run_daily_report.sh
```

## 可选推送

设置环境变量后，脚本会额外推送文本：

- `FEISHU_BOT_WEBHOOK_URL`
- `SLACK_WEBHOOK_URL`

当前定时任务默认使用飞书机器人身份发送交互卡片给 `FEISHU_REPORT_USER_ID`。完整 Markdown 报告也会保存在 `reports/latest.md`。

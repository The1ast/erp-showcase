# 跨境电商 ERP（Shopee / TikTok 多店铺运营系统）

一套面向跨境电商团队的自建 ERP，把多家 Shopee、TikTok Shop 店铺的商品、订单、广告、财务和客服数据集中到一个后台，并用规则引擎自动执行日常运营动作。

> 本仓库是用于展示的脱敏版本，只包含项目说明、架构图和几段代表性代码节选，不包含完整源码、配置、数据库或部署文件。

## ERP 做什么

- **订单与物流同步**：定时从平台开放接口拉取订单、物流状态和结算（escrow）数据，落入本地数据库，供报表和利润计算使用。
- **商品与上架**：采集箱、草稿箱、商品草稿编辑与发布，支持批量铺货；另有选款任务队列，把选品结果交给自动化流程上架并回写结果。
- **广告管理**：同步广告活动与每日花费，统一口径计算含税广告花费；按规则自动调整目标 ROAS、暂停或恢复广告。
- **财务与利润**：按店铺、按日汇总销售额、平台费用、广告花费和成本，计算利润；费率按月用真实结算数据校准。
- **客服与评价**：评价按星级分组，用标准模板自动回复；客服会话集中查看。
- **权限与日志**：后台按角色授权，所有自动动作写操作日志，关键数字进入日报。

设计原则：电商规则尽量做成后台全自动执行，只保留日志和日报数字，减少人工核对。

## 代表性代码

| 文件 | 说明 |
| --- | --- |
| [code/empty_burn_stoploss.py](code/empty_burn_stoploss.py) | **3 档空烧止损**：广告日规则的决策部分。第 1 档：昨日花费达标且 ROAS 偏低，抬高 ROAS 目标；第 2 档：连续多天命中，暂停并在次日满足条件后恢复；第 3 档：近 7 天花费达到门槛却 0 单，长停，只在每周试投日解冻一天。另有「扣广告后净利为负」保护、抬目标冷却期和零库存不恢复。 |
| [code/fee_calibration.py](code/fee_calibration.py) | **费率校准**：每月用上月已完成订单的真实结算数据，按「店铺 × 费项」拟合实际费率（佣金、服务费、交易手续费、活动费、订单广告费），并用最小二乘同时估计按比例费率和每单固定费。样本少于 30 单时保留旧费率；每次校准写版本记录，只影响之后的预估和定价，不回溯已结算订单。 |

两段代码都可以直接阅读；`empty_burn_stoploss.py` 末尾带示例，`python3 code/empty_burn_stoploss.py` 可运行。

## 架构

见 [architecture.md](architecture.md)。

## 技术栈

- 后端：Python（标准库 HTTP 服务为主），SQLite 存储
- 前端：服务端渲染页面 + 原生 JavaScript，部分模块使用 Next.js 外壳
- 调度：定时任务按小时 / 按日运行同步、规则和报表
- 外部接口：Shopee Open Platform、TikTok Shop Open API

---

## English summary

A self-hosted ERP for cross-border e-commerce teams running multiple Shopee and TikTok Shop stores. It syncs orders, logistics, settlement, products and ads into a local database, computes profit per store and per day, and runs rule engines that automate routine operations.

This repository is a sanitized showcase: a project overview, an architecture diagram and two representative code excerpts. It does not contain the full source, configuration, databases or deployment files.

- `code/empty_burn_stoploss.py`: three-tier stop-loss for ads that spend without converting. Tier 1 raises the target ROAS; tier 2 pauses an ad after consecutive bad days and resumes it the next day when conditions are met; tier 3 long-pauses an ad that spent above a threshold over 7 days with zero orders, unfreezing it for one trial day per week.
- `code/fee_calibration.py`: monthly calibration of platform fee rates per store from real settlement data, fitting proportional rates and per-order fixed fees by least squares, with versioned history.

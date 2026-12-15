# 架构图 / Architecture

```mermaid
flowchart LR
    subgraph Platforms["电商平台开放接口"]
        SP["Shopee Open Platform"]
        TK["TikTok Shop Open API"]
    end

    subgraph Sync["同步与调度层"]
        SCH["定时调度<br/>小时 / 日任务"]
        SYNC["订单 · 物流 · 结算同步"]
        ADSYNC["广告活动与每日花费同步"]
        TTSYNC["TikTok 店铺同步"]
    end

    DB[("本地数据库<br/>SQLite")]

    subgraph Rules["规则与计算层"]
        EB["3 档空烧止损<br/>抬目标 / 暂停恢复 / 长停"]
        ROAS["ROAS 目标调整规则"]
        LOCK["人工暂停锁定"]
        SPEND["广告花费统一口径<br/>汇率 + 分站点税率，按分计算"]
        FEE["费率校准<br/>按月拟合店铺费率"]
        PROFIT["利润与财务报表"]
        REVIEW["评价自动回复"]
    end

    subgraph Product["商品与上架"]
        COLLECT["采集箱 / 草稿箱"]
        DRAFT["商品草稿编辑与发布"]
        QUEUE["选款任务队列"]
    end

    subgraph Web["Web 后台"]
        UI["页面与接口<br/>订单 · 商品 · 广告 · 财务 · 客服"]
        RBAC["角色权限"]
        BRIEF["操作日志与日报"]
    end

    USER["运营 / 管理人员<br/>浏览器"]

    SP --> SYNC
    SP --> ADSYNC
    TK --> TTSYNC
    SCH --> SYNC
    SCH --> ADSYNC
    SCH --> TTSYNC
    SYNC --> DB
    ADSYNC --> DB
    TTSYNC --> DB

    ADSYNC -- "同步完成后触发" --> EB
    SCH -- "每日执行" --> EB
    DB --> EB
    DB --> SPEND
    SPEND --> EB
    LOCK -- "锁定期间禁止自动恢复" --> EB
    EB --> ROAS
    ROAS -- "调整目标 ROAS / 暂停 / 恢复" --> SP

    SCH -- "每月执行" --> FEE
    DB --> FEE
    FEE -- "更新费率模板" --> DB
    DB --> PROFIT
    SPEND --> PROFIT
    FEE --> PROFIT

    COLLECT --> DRAFT
    QUEUE --> DRAFT
    DRAFT -- "发布商品" --> SP
    DRAFT -- "发布商品" --> TK

    DB --> REVIEW
    REVIEW -- "回复评价" --> SP

    DB --> UI
    PROFIT --> UI
    RBAC --> UI
    EB --> BRIEF
    FEE --> BRIEF
    BRIEF --> UI
    USER --> UI
```

## 模块说明

- **同步与调度层**：定时任务按小时或按日从平台开放接口拉取订单、物流、结算、广告和 TikTok 店铺数据，写入本地数据库。
- **本地数据库**：SQLite，保存订单、结算、广告日数据、商品、费率模板、规则状态和操作日志。
- **规则与计算层**：
  - 3 档空烧止损在每日调度和广告同步完成后运行，结合统一口径的广告花费和人工暂停锁定，决定抬高 ROAS 目标、暂停或恢复广告。
  - 费率校准每月用上月结算数据更新店铺费率模板，供利润预估和定价使用。
  - 利润与财务报表汇总销售、平台费用、广告花费和成本。
- **商品与上架**：采集箱、草稿箱和选款任务队列汇入商品草稿，编辑后发布到平台。
- **Web 后台**：按角色授权访问各模块页面，自动动作写入操作日志并汇总到日报。

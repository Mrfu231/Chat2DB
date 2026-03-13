# Polymarket 全自动 LP 挖矿机器人实施手册（前 15 排名目标）

## 1. 目标拆解（对应你的需求）

| 模块 | 目标 | 落地机制 |
|---|---|---|
| sampling-markets | 发现可挖矿市场并持续采样 | 定时拉奖励市场列表 + WS 市场数据 |
| market/user WS | 接收盘口、成交、账户更新 | market WS + user WS 双通道 |
| Yes/No 双 bid | 同时挂 YES/NO 买单 | 同一个 market 内成对下单 |
| post-only | 避免吃单 | 所有委托强制 post-only |
| heartbeat | 链路存活检测 | N 秒无行情/无回报触发保护 |
| scoring 检查 | 保证奖励得分有效 | 定时拉评分，不达标降权或撤单 |
| kill switch | 黑天鹅保护 | 心跳超时、库存超限、异常波动即停机 |
| size 动态模型 | 交易量驱动 size | 按 volume_5m 调整挂单量 |
| inventory skew | 仓位偏斜纠偏 | YES/NO 库存不平衡时偏移报价 |
| GTD | 到期失效订单 | 每轮重挂并设置 expire_ts |
| batch orders | 批量下单提效 | 按 market 聚合后批量提交 |
| 重启恢复 | 避免断电后失忆 | 本地状态持久化（position/归因） |
| 多市场调度 | 并行管理多个市场 | 奖励优先级 + 主循环调度 |
| 市场优先级切换 | 动态切换主战场 | reward-weight-fee 综合评分 |
| fee/reward 统一优化 | 提升净收益 | 目标函数 = 预估奖励 - 手续费 - 风险惩罚 |
| 统计归因面板 | 可解释收益来源 | pnl / fee / reward 三路归因 |

---

## 2. 推荐架构（机械化执行）

1. **数据层**
   - REST: 奖励配置、最小 size、费率、评分。
   - WS: 盘口/成交/账户。
2. **策略层**
   - 目标市场筛选（前 15 可竞争区间）。
   - 双边 post-only 报价。
   - size 动态 + inventory skew。
3. **执行层**
   - GTD + batch 下单。
   - 异常撤单与 kill switch。
4. **状态层**
   - 本地持久化（重启恢复）。
   - 归因看板输出。

---

## 3. 关键模型

### 3.1 size 动态模型（交易量联动）

- 设 `base_size` 为基础量；`min_size` 来自奖励规则。
- 使用 `volume_5m / baseline_volume` 做波动倍率。
- 建议函数：

```text
size = clamp(min_size, max_size, base_size * sqrt(volume_ratio))
```

优点：高流动市场增大挂单，低流动市场自动收缩，避免无效占用保证金。

### 3.2 inventory skew（库存偏斜）

- 库存失衡量：`imbalance = yes_inventory - no_inventory`
- 报价偏移：

```text
yes_bid_shift = -k * imbalance / max_inventory
no_bid_shift  = +k * imbalance / max_inventory
```

作用：库存偏向 YES 时，降低 YES 报价并提高 NO 报价，自动回归中性。

### 3.3 fee/reward 统一优化

```text
market_score = reward_per_hour * score_weight - fee_cost - risk_penalty
```

每轮调度按 `market_score` 重排，自动完成市场优先级切换。

---

## 4. 风控清单（必须上线）

- 心跳超时（market/user 任一断流）=> 暂停下单 + 全撤。
- 库存超阈值 => 只允许减仓方向挂单。
- score 连续低于阈值 => 降权/退出该市场。
- API 错误率过高 => kill switch。
- 滑点/价差异常扩大 => 降低 size 或停挂。

---

## 5. 代码入口

已提供一个 Python 骨架实现：

- `scripts/polymarket_lp_bot.py`

该骨架包含：
- sampling + market/user WS 占位实现
- Yes/No 双 bid + post-only + GTD
- batch orders
- size 动态模型
- inventory skew
- scoring 检查
- kill switch
- 重启恢复
- 多市场调度与优先级切换
- 归因面板基础结构

---

## 6. 实盘前检查（务必逐项验证）

1. API 签名与权限（下单/撤单/查询）
2. 最小下单单位与价格精度
3. post-only 被拒单的回补逻辑
4. GTD 到期后是否被交易所正确清理
5. score 刷新延迟对策略影响
6. 批量下单失败时的原子性补偿
7. 重启恢复后未完成订单对账


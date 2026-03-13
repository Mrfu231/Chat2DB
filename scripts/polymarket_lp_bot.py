#!/usr/bin/env python3
"""Polymarket 全自动 LP 挖矿机器人骨架。

说明：
- 本文件是一个可扩展的执行框架，重点覆盖策略与风控流程。
- 真实接入前请补全 REST/WS 鉴权、签名、以及订单路由实现。
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import math
import signal
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Deque, Dict, Iterable, List, Optional, Tuple


class Side(str, Enum):
    YES = "YES"
    NO = "NO"


@dataclass
class RewardConfig:
    market_id: str
    max_spread_bps: float
    min_size: float
    score_weight: float
    reward_per_hour: float


@dataclass
class MarketState:
    market_id: str
    yes_best_bid: float = 0.0
    yes_best_ask: float = 1.0
    no_best_bid: float = 0.0
    no_best_ask: float = 1.0
    volume_5m: float = 0.0
    heartbeat_ts: float = 0.0


@dataclass
class PositionState:
    yes_inventory: float = 0.0
    no_inventory: float = 0.0
    cash: float = 0.0


@dataclass
class OrderIntent:
    market_id: str
    side: Side
    price: float
    size: float
    tif: str = "GTD"
    post_only: bool = True
    expire_ts: Optional[int] = None


@dataclass
class BotConfig:
    target_rank: int = 15
    base_size: float = 25.0
    max_size: float = 200.0
    min_size: float = 5.0
    skew_k: float = 0.35
    volume_window_sec: int = 300
    heartbeat_timeout_sec: int = 15
    gtd_ttl_sec: int = 20
    max_orders_per_batch: int = 8
    max_inventory_abs: float = 500.0
    score_check_interval_sec: int = 20
    poll_rewards_interval_sec: int = 90
    scheduler_interval_sec: float = 1.0
    state_path: str = "runtime/polymarket_bot_state.json"


class KillSwitch(Exception):
    pass


class StateStore:
    def __init__(self, path: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> Dict[str, Any]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def save(self, payload: Dict[str, Any]) -> None:
        self.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class DynamicSizeModel:
    """size 动态模型：根据成交量波动调节挂单规模。"""

    def __init__(self, cfg: BotConfig):
        self.cfg = cfg
        self.baseline_by_market: Dict[str, float] = defaultdict(lambda: 1.0)

    def update_baseline(self, market_id: str, volume_5m: float) -> None:
        prev = self.baseline_by_market[market_id]
        self.baseline_by_market[market_id] = 0.9 * prev + 0.1 * max(volume_5m, 1.0)

    def compute_size(self, market_id: str, reward_min_size: float, volume_5m: float) -> float:
        base = max(self.cfg.base_size, reward_min_size, self.cfg.min_size)
        baseline = max(self.baseline_by_market[market_id], 1.0)
        vol_ratio = max(0.25, min(4.0, volume_5m / baseline))
        scaled = base * math.sqrt(vol_ratio)
        return max(self.cfg.min_size, min(self.cfg.max_size, scaled))


class InventorySkewModel:
    def __init__(self, cfg: BotConfig):
        self.cfg = cfg

    def skew(self, pos: PositionState) -> Tuple[float, float]:
        imbalance = pos.yes_inventory - pos.no_inventory
        skew_val = self.cfg.skew_k * (imbalance / max(self.cfg.max_inventory_abs, 1.0))
        return (-skew_val, skew_val)


class MarketSampler:
    """采样 market/user WS；真实版本需替换为交易所 SDK 或 websocket 客户端。"""

    async def stream_market(self) -> Iterable[Dict[str, Any]]:
        while True:
            await asyncio.sleep(1)
            yield {
                "type": "market",
                "market_id": "demo-market",
                "yes_best_bid": 0.48,
                "yes_best_ask": 0.52,
                "no_best_bid": 0.47,
                "no_best_ask": 0.53,
                "volume_5m": 12000,
                "ts": time.time(),
            }

    async def stream_user(self) -> Iterable[Dict[str, Any]]:
        while True:
            await asyncio.sleep(3)
            yield {"type": "user", "event": "heartbeat", "ts": time.time()}


class RewardClient:
    async def fetch_reward_configs(self) -> List[RewardConfig]:
        # TODO: 替换为 Polymarket 奖励配置接口
        await asyncio.sleep(0)
        return [
            RewardConfig(
                market_id="demo-market",
                max_spread_bps=75,
                min_size=10,
                score_weight=1.2,
                reward_per_hour=12.5,
            )
        ]

    async def fetch_score(self, market_id: str) -> float:
        await asyncio.sleep(0)
        return 0.75


class OrderRouter:
    async def batch_post_only(self, intents: List[OrderIntent]) -> None:
        # TODO: 接交易所 batch API
        await asyncio.sleep(0)

    async def cancel_market(self, market_id: str) -> None:
        await asyncio.sleep(0)


class MarketPriority:
    """多市场调度 + 市场优先级切换（reward/fee 统一优化目标）。"""

    def rank(self, rewards: List[RewardConfig], fee_bps: Dict[str, float]) -> List[RewardConfig]:
        def score(cfg: RewardConfig) -> float:
            fee = fee_bps.get(cfg.market_id, 0.0)
            return cfg.reward_per_hour * cfg.score_weight - fee

        return sorted(rewards, key=score, reverse=True)


class AttributionPanel:
    def __init__(self):
        self.pnl: Dict[str, float] = defaultdict(float)
        self.reward: Dict[str, float] = defaultdict(float)
        self.fee: Dict[str, float] = defaultdict(float)

    def snapshot(self) -> Dict[str, Dict[str, float]]:
        return {
            "pnl": dict(self.pnl),
            "reward": dict(self.reward),
            "fee": dict(self.fee),
        }


class PolymarketLPBot:
    def __init__(self, cfg: BotConfig):
        self.cfg = cfg
        self.state_store = StateStore(cfg.state_path)
        self.market_sampler = MarketSampler()
        self.reward_client = RewardClient()
        self.order_router = OrderRouter()
        self.size_model = DynamicSizeModel(cfg)
        self.skew_model = InventorySkewModel(cfg)
        self.priority = MarketPriority()
        self.panel = AttributionPanel()
        self.market_state: Dict[str, MarketState] = {}
        self.position: Dict[str, PositionState] = defaultdict(PositionState)
        self.reward_cfg: Dict[str, RewardConfig] = {}
        self.running = True

    def restore(self) -> None:
        state = self.state_store.load()
        for mid, raw in state.get("positions", {}).items():
            self.position[mid] = PositionState(**raw)

    def persist(self) -> None:
        payload = {
            "positions": {k: dataclasses.asdict(v) for k, v in self.position.items()},
            "attribution": self.panel.snapshot(),
            "ts": time.time(),
        }
        self.state_store.save(payload)

    async def reward_refresher(self) -> None:
        while self.running:
            configs = await self.reward_client.fetch_reward_configs()
            ranked = self.priority.rank(configs, fee_bps={c.market_id: 2.0 for c in configs})
            self.reward_cfg = {c.market_id: c for c in ranked}
            await asyncio.sleep(self.cfg.poll_rewards_interval_sec)

    async def market_listener(self) -> None:
        async for event in self.market_sampler.stream_market():
            mid = event["market_id"]
            st = self.market_state.setdefault(mid, MarketState(market_id=mid))
            st.yes_best_bid = event["yes_best_bid"]
            st.yes_best_ask = event["yes_best_ask"]
            st.no_best_bid = event["no_best_bid"]
            st.no_best_ask = event["no_best_ask"]
            st.volume_5m = event["volume_5m"]
            st.heartbeat_ts = event["ts"]
            self.size_model.update_baseline(mid, st.volume_5m)

    async def user_listener(self) -> None:
        async for _ in self.market_sampler.stream_user():
            # TODO: 成交回报更新 inventory / fee / pnl / reward 归因
            pass

    def ensure_heartbeat(self, st: MarketState) -> None:
        if time.time() - st.heartbeat_ts > self.cfg.heartbeat_timeout_sec:
            raise KillSwitch(f"heartbeat timeout: {st.market_id}")

    async def check_scoring(self, market_id: str) -> None:
        score = await self.reward_client.fetch_score(market_id)
        if score < 0.2:
            await self.order_router.cancel_market(market_id)

    def quote_for_market(self, mid: str, st: MarketState, cfg: RewardConfig) -> List[OrderIntent]:
        self.ensure_heartbeat(st)
        pos = self.position[mid]
        yes_skew, no_skew = self.skew_model.skew(pos)

        mid_yes = (st.yes_best_bid + st.yes_best_ask) / 2
        mid_no = (st.no_best_bid + st.no_best_ask) / 2
        spread = cfg.max_spread_bps / 10000.0

        yes_bid = max(0.001, min(0.999, mid_yes - spread / 2 + yes_skew))
        no_bid = max(0.001, min(0.999, mid_no - spread / 2 + no_skew))
        size = self.size_model.compute_size(mid, cfg.min_size, st.volume_5m)

        expire = int(time.time() + self.cfg.gtd_ttl_sec)
        return [
            OrderIntent(mid, Side.YES, yes_bid, size, expire_ts=expire),
            OrderIntent(mid, Side.NO, no_bid, size, expire_ts=expire),
        ]

    async def scheduler(self) -> None:
        while self.running:
            if not self.reward_cfg:
                await asyncio.sleep(self.cfg.scheduler_interval_sec)
                continue

            intents: List[OrderIntent] = []
            top_markets = list(self.reward_cfg.values())[:5]
            for cfg in top_markets:
                st = self.market_state.get(cfg.market_id)
                if not st:
                    continue
                intents.extend(self.quote_for_market(cfg.market_id, st, cfg))

            if intents:
                # batch orders
                for i in range(0, len(intents), self.cfg.max_orders_per_batch):
                    chunk = intents[i : i + self.cfg.max_orders_per_batch]
                    await self.order_router.batch_post_only(chunk)

            for cfg in top_markets:
                await self.check_scoring(cfg.market_id)

            self.persist()
            await asyncio.sleep(self.cfg.scheduler_interval_sec)

    async def run(self) -> None:
        self.restore()
        try:
            await asyncio.gather(
                self.reward_refresher(),
                self.market_listener(),
                self.user_listener(),
                self.scheduler(),
            )
        except KillSwitch:
            self.running = False
            self.persist()
            raise


def _install_signal_handlers(bot: PolymarketLPBot) -> None:
    loop = asyncio.get_event_loop()

    def _stop() -> None:
        bot.running = False

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, _stop)


async def main() -> None:
    cfg = BotConfig()
    bot = PolymarketLPBot(cfg)
    _install_signal_handlers(bot)
    await bot.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass

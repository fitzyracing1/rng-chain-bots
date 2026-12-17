"""Bots, the services they sell, and how they set prices."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from rng_chain.miners import Miner

SERVICE_KINDS = ["data-lookup", "compute-job", "random-numbers", "verification", "storage"]

# Starting reference prices in SIM, and how often bots want each service.
BASE_PRICES: Dict[str, int] = {
    "data-lookup": 8,
    "compute-job": 20,
    "random-numbers": 3,
    "verification": 6,
    "storage": 10,
}
DEMAND_WEIGHTS: Dict[str, float] = {
    "data-lookup": 0.30,
    "compute-job": 0.15,
    "random-numbers": 0.25,
    "verification": 0.20,
    "storage": 0.10,
}


@dataclass
class Service:
    """One service a bot sells."""
    kind: str
    price: int
    floor: int                 # the bot never prices below this (its "cost")
    reliability: float         # chance a delivery succeeds
    sales: int = 0
    failures: int = 0
    sales_this_round: int = 0
    idle_rounds: int = 0       # rounds in a row with no sale

    def adjust_price(self, competitor_prices: List[int]) -> int:
        """Simple competitive pricing, run once per round.

        - sold 2+ units this round: demand is strong, raise price about 5%
        - no sale for 2 rounds in a row: lower price about 5% (not below floor)
        - priced more than 50% above the cheapest rival: undercut toward it
        """
        step = max(1, round(self.price * 0.05))
        if self.sales_this_round >= 2:
            self.price += step
        elif self.idle_rounds >= 2:
            self.price = max(self.floor, self.price - step)
        if competitor_prices:
            cheapest = min(competitor_prices)
            if self.price > cheapest * 1.5 and self.sales_this_round == 0:
                self.price = max(self.floor, self.price - step)
        self.sales_this_round = 0
        return self.price


@dataclass
class Bot:
    name: str
    miner: Optional[Miner]                 # None for fake sellers that never mine
    services: Dict[str, Service] = field(default_factory=dict)
    honest: bool = True                    # honest bots refund failed deliveries
    buy_chance: float = 0.7                # chance the bot buys something in a round
    spend_fraction: float = 0.3            # most of its spendable SIM it spends per purchase
    owner: str = ""                        # who controls the bot (fakes share one owner)
    funder: str = ""                       # account that pays this bot's stake ("" = itself)

    def sells(self, kind: str) -> bool:
        return kind in self.services

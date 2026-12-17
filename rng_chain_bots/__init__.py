"""rng-chain-bots: a bot economy that uses rng-chain's SIM play-money coin.

Derived from fitzyracing1/rng-chain. Everything is simulated: no real crypto,
wallets, keys, payments, network or APIs.
"""

from .bots import Bot, Service, SERVICE_KINDS, BASE_PRICES
from .market import Market, MarketConfig, Trade, STAKE_POOL
from .registry import Registry, work_proof_ok, find_work_proof
from .stats import summarize

__all__ = [
    "Bot", "Service", "SERVICE_KINDS", "BASE_PRICES", "Market", "MarketConfig",
    "Trade", "STAKE_POOL", "Registry", "work_proof_ok", "find_work_proof", "summarize",
]
__version__ = "0.1.0"

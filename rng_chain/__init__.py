"""rng-chain: a sandbox blockchain mined by random number generators.

SIM coins only. No real keys, wallets, or cryptocurrency.
"""

from .block import Block, Transaction, GENESIS_PREV_HASH
from .chain import Blockchain, ChainParams, ValidationError, BLOCK_REWARD
from .miners import Miner, RNGSource, SeededSource, SecretsSource, OsUrandomSource, WeakSource

__all__ = [
    "Block", "Transaction", "GENESIS_PREV_HASH", "Blockchain", "ChainParams",
    "ValidationError", "BLOCK_REWARD", "Miner", "RNGSource", "SeededSource",
    "SecretsSource", "OsUrandomSource", "WeakSource",
]
__version__ = "0.1.0"

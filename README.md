# rng-chain-bots

A **sandbox bot economy** built on top of rng-chain. A population of computer bots
mines the play-money **SIM** coin with random number generators, then spends it on
each other's services. Every payment is an on-chain SIM transaction that gets mined
into a block.

This project is a separate copy derived from
[fitzyracing1/rng-chain](https://github.com/fitzyracing1/rng-chain). The original
chain code lives unchanged in the `rng_chain/` folder (with its own tests), and the
bot economy is new in `rng_chain_bots/`.

Everything is simulated, in plain Python 3 (standard library only). SIM is play
money. There are **no real cryptocurrency, wallets, keys, payments, network calls or
APIs**.

## Quick start

```
python -m rng_chain_bots demo        # scripted, seeded demo; ends with "Checks: N/N passed -> PASS"
python -m rng_chain_bots report      # run a market and print its stats
python -m rng_chain_bots report --fakes 20 --no-defense   # watch a sybil attack with no defense
python -m rng_chain_bots report --json summary.json        # also export the JSON summary
python -m unittest discover -s tests -t .                  # run all tests
```

## How it works, in plain English

**Bots.** Each bot has a name, its own random number generator for mining, a SIM
balance, and one or two services it sells: data lookups, compute jobs,
random-numbers-as-a-service, verification, or storage. Each service has a price, a
floor price the bot will not go under, and a reliability (how often it delivers).

**Each round** of the market:

1. Bots that want something pick a service type (data lookups and random numbers
   are wanted most often) and a budget (up to 30% of what they can spend).
2. They look at the offers from registered sellers and pick the best value:
   reputation divided by price. One time in ten they try a random seller instead,
   so newcomers get a chance.
3. The buyer pays the seller with a SIM transaction.
4. The seller delivers. Usually it works; sometimes it fails. Honest bots refund a
   failed delivery with another SIM transaction.
5. The seller's reputation updates: (good deliveries + 1) / (all deliveries + 2),
   so a new seller starts at 0.5. Sellers under 0.3 after 3 or more trades are
   dropped from the offers.
6. All the round's transactions are mined into one block. The bots race to solve it
   with their random number generators, exactly as in rng-chain, and the winner
   earns the block reward (10 SIM by default). That reward is the only way new SIM
   is created.
7. Sellers reprice: sold 2 or more this round means raise about 5%; nothing sold for
   2 rounds means cut about 5%; priced more than 50% over the cheapest rival with no
   sale means cut again. Never below the floor.

**Chain guarantees are kept.** The market only queues transactions the chain would
accept, and the chain checks them again when it mines. The full chain still
re-validates from scratch: hashes link, every block's winning random number still
solves it, no account overspends or double spends, and editing any payment is
detected.

## Sybil defense

On a real network, one person could create thousands of fake sellers for free.
The demo shows an attacker listing 20 fake sellers that undercut everyone and never
deliver (and never refund).

With the defense **on** (the default), registering a seller needs:

- **a mined-work proof**: the bot draws random numbers until
  sha256("register|name|number") falls under a target, about 2,000 draws on
  average. Anyone can re-check it, and it only works for that one name.
- **a stake** of 25 SIM, paid on-chain to the STAKE-POOL account. Brand new fake
  accounts have no SIM, so the attacker has to fund every stake.

With the default seed, the demo prints:

| | fakes listed | scam purchases | SIM lost to fakes |
| --- | --- | --- | --- |
| defense off | 20 / 20 | 60 | 206 |
| defense on | 2 / 20 | 6 | 23 |

Reputation catches fakes after a few bad deliveries either way, but without the
defense there are so many of them that buyers keep getting burned.

## What the report shows

- what bots buy most often and what they spend the most SIM on (after refunds)
- top earners by sales revenue, with mining income and start/end balances
- average price per service, every round (price trends)
- money supply: genesis SIM, SIM minted by block rewards, and inflation
- money velocity: total SIM spent / average SIM supply over the run
- the sybil numbers, when an attacker is present

The same numbers are exported as JSON with `--json`.

## Limits

- One program, no network, no forks. Bots take turns inside one process.
- Names are not backed by real signatures. The stake and mined-work proof make fake
  sellers expensive, not impossible.
- Buyers, sellers, quality and failures are simple simulated rules, not real AI
  bots or real services. Prices and demand are made-up numbers.
- Seeded runs are fully reproducible. Same seed, same chain and same stats.
- SIM has no value. Turning this into real money would need real signatures, a real
  network, and legal review.

## License

MIT. See LICENSE.

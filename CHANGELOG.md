# Changelog

All notable changes to this project are documented here. Format based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning follows
[SemVer](https://semver.org/).

## [Unreleased]

### Fixed
- Grid orders now rest at the grid lines: a buy fills at the first line below the last traded line and a sell at the first line above it. Previously both sides fired at the tick price when it crossed the midpoint between lines, so a chop around a midpoint bought and sold for a few cents instead of one grid step.
- A move across several lines now trades once per line crossed, each at its line price, so a gap down and the climb back stay paired instead of buying once and selling several times.
- Take-profit / stop-loss no longer mark the grid stopped before the liquidation fills. The sell is re-sent on every tick until the exchange balance shows the inventory is gone; `stopped` turns true only then.
- `SimulatedExchange` keeps balances as exact decimals, so lot sizes such as `0.1` no longer drift (`0.3 - 0.1 - 0.1` left `0.09999999999999998`, which blocked the last sell).
- `GridStrategy` and `BotConfig` reject NaN/infinite inputs (and `on_price` rejects a NaN, infinite or non-positive tick), a `stop_loss` at or above `lower`, and a `take_profit` at or below `upper` (either would trip on the first tick). `BotConfig` now applies the strategy's own validation.

### Added
- Optional `lot_step` (strategy and config): `quantity` must be a whole multiple of it, and the liquidation sell is rounded down to it so leftover dust counts as flat.

## [0.2.0] - 2025

### Added
- Geometric (log-spaced) grid spacing via `GridSpacing`, alongside the existing arithmetic grid.
- Take-profit and stop-loss bounds that liquidate inventory once and halt the grid on a breakout.
- Trailing grid that slides the ladder up to re-center on an upside breakout.
- `metrics` module with `returns`, `max_drawdown`, `sharpe_ratio`, and `cagr`.
- Enriched `BacktestResult` report: `num_buys`/`num_sells`, `total_fees`, `max_drawdown_pct`, `sharpe()`, and `cagr_pct()`.
- `BotConfig` — a validated, JSON-serialisable run configuration with `build_strategy()` / `build_exchange()` helpers.
- CLI subcommands: `backtest` (run from a JSON config, optionally on a price CSV) and `init-config`; `demo` gains a `--spacing` option and a rich report table.
- `numpy` dependency for vectorised metrics.

### Changed
- Roughly tripled the test suite (18 → 60 cases) covering geometric grids, risk controls, metrics, config, and the CLI.

## [0.1.0] - 2025

### Added
- Initial release of grid-trading-bot: Grid trading bot with a configurable price grid, simulated exchange, and backtest.

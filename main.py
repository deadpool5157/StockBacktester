"""Application entry point for StockBacktester."""

from modules.market_update_engine import run_market_update


def main() -> None:
    """Run the complete end-to-end market update workflow."""
    print("=" * 60)
    print("        STOCK BACKTESTER")
    print("=" * 60)

    run_market_update()


if __name__ == "__main__":
    main()

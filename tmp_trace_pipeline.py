from pathlib import Path
from modules.database import get_connection
from modules.screener import screen_stocks

screened = screen_stocks(db_path='stockbacktester.db')
print('Screened stocks', len(screened))

conn = get_connection('stockbacktester.db')
try:
    strategy_rows = conn.execute('SELECT symbol, buy_signal FROM strategy_signals ORDER BY symbol').fetchall()
    print('strategy_signals table rows', len(strategy_rows))
    buy_signals = [row for row in strategy_rows if str(row['buy_signal']).upper() == 'BUY']
    print('BUY signals', len(buy_signals))
    print('BUY symbols', [row['symbol'] for row in buy_signals])

    backtest_rows = conn.execute('SELECT symbol FROM backtest_results ORDER BY symbol').fetchall()
    print('backtest_results rows', len(backtest_rows))
finally:
    conn.close()

for path in sorted(Path('reports').glob('*.xlsx')):
    print('xlsx', path)
for path in sorted(Path('reports').glob('*.csv')):
    print('csv', path)

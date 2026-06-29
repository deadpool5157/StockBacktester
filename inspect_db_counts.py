import sqlite3

con = sqlite3.connect('stockbacktester.db')
cur = con.cursor()
print('stocks', cur.execute('select count(*) from stocks').fetchone()[0])
print('fundamentals', cur.execute('select count(*) from fundamentals').fetchone()[0])
print('fundamental_history', cur.execute('select count(*) from fundamental_history').fetchone()[0])
print('signals', cur.execute('select count(*) from signals').fetchone()[0])
print('backtest_results', cur.execute('select count(*) from backtest_results').fetchone()[0])
print('buy_signals', cur.execute("select count(*) from signals where buy_signal = 'BUY'").fetchone()[0])
print('sample_signals', cur.execute('select symbol, buy_signal from signals order by id limit 10').fetchall())
con.close()

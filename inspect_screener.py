import sqlite3
con = sqlite3.connect('stockbacktester.db')
cur = con.cursor()
print('fundamentals rows', cur.execute('select symbol from fundamentals order by symbol').fetchall())
print('history rows', cur.execute('select count(*) from fundamental_history').fetchone()[0])
print('screener result count', len(cur.execute("select s.symbol, s.company_name, f.industry, f.price, f.market_cap, f.pat from stocks s join fundamentals f on f.symbol=s.symbol where s.series='EQ'").fetchall()))
con.close()

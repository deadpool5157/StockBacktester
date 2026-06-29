import sqlite3
from pathlib import Path

p = Path('stockbacktester.db')
print('exists', p.exists())
if p.exists():
    con = sqlite3.connect(p)
    cur = con.cursor()
    print('stocks count', cur.execute('select count(*) from stocks').fetchone()[0])
    print('reliance stocks', cur.execute("select symbol from stocks where symbol like '%RELIANCE%' order by symbol limit 20").fetchall())
    print('fundamentals count', cur.execute('select count(*) from fundamentals').fetchone()[0])
    print('fundamental rows with reliance', cur.execute("select symbol from fundamentals where symbol like '%RELIANCE%' order by symbol").fetchall())
    con.close()

from modules.database import get_connection
from modules.screener import _top_industry_stocks, _positive_pat_stable_or_increasing, _has_no_yearly_losses

conn = get_connection('stockbacktester.db')
rows = [dict(r) for r in conn.execute("""
SELECT s.symbol, s.company_name, f.industry, f.price, f.market_cap, f.pat
FROM stocks AS s
JOIN fundamentals AS f ON f.symbol = s.symbol
WHERE s.series = 'EQ'
""").fetchall()]
conn.close()

top = _top_industry_stocks(rows)
print('top rows', len(top))
for row in top:
    if row.get('price') is None or row.get('market_cap') is None or row.get('pat') is None:
        continue
    if float(row.get('price') or 0) <= 40 or float(row.get('market_cap') or 0) < 10000 or float(row.get('pat') or 0) <= 0:
        continue
    sym = row['symbol']
    print(sym, 'price', row['price'], 'market', row['market_cap'], 'pat', row['pat'], 'stable', _positive_pat_stable_or_increasing(sym, 'stockbacktester.db'), 'noloss', _has_no_yearly_losses(sym, 'stockbacktester.db'))

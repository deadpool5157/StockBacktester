import sqlite3
from modules.database import get_connection

conn = get_connection('stockbacktester.db')
for symbol in ['ADANIPOWER','ADANIGREEN','AIIL','RELIANCE','TCS','ADANIENSOL']:
    rows = conn.execute(
        "SELECT financial_year, net_profit FROM fundamental_history WHERE symbol = ? ORDER BY financial_year DESC",
        (symbol,),
    ).fetchall()
    print(symbol, rows)
conn.close()

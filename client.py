import sqlite3
import re
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "database.sqlite")

print("DB PATH:", DB_PATH)

READ_ONLY_FORBIDDEN = {
    "insert", "update", "delete",
    "drop", "alter", "truncate", "create", "replace"
}

def _enforce_read_only(sql: str):
    s = sql.lower()
    for kw in READ_ONLY_FORBIDDEN:
        if re.search(rf"\b{kw}\b", s):
            raise ValueError(f"Forbidden SQL operation: {kw}")

def execute_sql(sql: str, max_rows: int = 100):
    _enforce_read_only(sql)

    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    cur.execute(sql)
    rows = cur.fetchmany(max_rows)

    conn.close()
    return [dict(r) for r in rows]

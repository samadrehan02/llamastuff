import re
import sqlparse

def has_unbalanced_quotes(s: str) -> bool:
    return s.count("'") % 2 != 0 or s.count('"') % 2 != 0

def has_table_alias(sql: str) -> bool:
    keywords = {
        "where", "join", "on", "group",
        "order", "limit", "inner",
        "left", "right", "full", "cross"
    }

    for m in re.finditer(
        r"\b(from|join)\s+(\w+)\s+(\w+)\b",
        sql,
        re.IGNORECASE
    ):
        if m.group(3).lower() not in keywords:
            return True
    return False

def parse_schema_to_map(schema_text: str) -> dict:
    mapping = {}
    cur = None

    for line in schema_text.splitlines():
        line = line.strip()
        if line.lower().startswith("table:"):
            cur = line.split(":", 1)[1].strip()
            mapping[cur] = set()
        elif line.lower().startswith("columns:") and cur:
            cols = line.split(":", 1)[1]
            for c in cols.split(","):
                mapping[cur].add(c.strip().split()[0])
    return mapping

def schema_check(sql: str, schema_map: dict) -> list[str]:
    problems = []

    for tbl, col in re.findall(r"(\w+)\.(\w+)", sql):
        if tbl not in schema_map:
            problems.append(f"Table {tbl} not in schema")
        elif col not in schema_map[tbl]:
            problems.append(f"Column {tbl}.{col} not in schema")

    return problems

def valid_sql(sql: str, schema_text: str) -> tuple[bool, str]:
    if not sql:
        return False, "Empty SQL"

    if has_unbalanced_quotes(sql):
        return False, "Unbalanced quotes"

    if has_table_alias(sql):
        return False, "Table aliases not allowed"

    try:
        parsed = sqlparse.parse(sql)
        if len(parsed) != 1:
            return False, "Multiple statements"
    except Exception as e:
        return False, f"Parse error: {e}"

    schema_map = parse_schema_to_map(schema_text)
    problems = schema_check(sql, schema_map)

    if problems:
        return False, "; ".join(problems)

    return True, ""

import re
from app.util import extract_country_from_sql

STATUS_NORMALIZATION = {
    "delivered": "Delivered",
    "shipped": "Shipped",
    "pending": "Pending",
    "dispatch": "Dispatched",
    "dispatched": "Dispatched",
}

def derive_constraints(question: str, schema_name: str, role: str, prev_sql: str | None) -> dict:
    q = question.lower()

    country = None
    if "india" in q:
        country = "India"
    elif "usa" in q or "us" in q:
        country = "USA"
    elif "uk" in q:
        country = "UK"

    if not country and prev_sql:
        country = extract_country_from_sql(prev_sql)

    return {
        "is_followup": bool(prev_sql),
        "needs_orders": "order" in q or (prev_sql and "Orders" in prev_sql),
        "needs_shippings": any(w in q for w in ["shipped", "delivered", "dispatched"]),
        "shipping_state": next(
            (v for k, v in STATUS_NORMALIZATION.items() if k in q),
            None
        ),
        "country": country,
    }


def apply_followup_constraints(sql: str, constraints: dict) -> str:
    if constraints.get("shipping_state"):
        if "WHERE" in sql.upper():
            sql = sql.replace(
                " LIMIT",
                f" AND Shippings.status_text = '{constraints['shipping_state']}' LIMIT"
            )
        else:
            sql = sql.replace(
                " LIMIT",
                f" WHERE Shippings.status_text = '{constraints['shipping_state']}' LIMIT"
            )
    return sql


def enforce_country(sql: str, country: str | None) -> str:
    if not country:
        return sql

    if re.search(r"Customers\.country\s*=", sql, re.IGNORECASE):
        return sql

    if "WHERE" in sql.upper():
        return sql.replace(
            " WHERE ",
            f" WHERE Customers.country = '{country}' AND ",
            1
        )

    return sql.replace(
        " LIMIT",
        f" WHERE Customers.country = '{country}' LIMIT"
    )


def ensure_shipping_join(sql: str) -> str:
    if re.search(r"\bJOIN\s+Shippings\b", sql, re.IGNORECASE):
        return sql

    m = re.search(r"\bFROM\s+Customers\b", sql, re.IGNORECASE)
    if not m:
        return sql

    pos = m.end()
    return (
        sql[:pos]
        + " JOIN Orders ON Customers.customer_id = Orders.customer_id "
          "JOIN Shippings ON Orders.order_id = Shippings.order_id"
        + sql[pos:]
    )


def enforce_shipping_identity(sql: str, question: str, role: str) -> str:
    if role != "ops":
        return sql

    q = question.lower()
    if not any(p in q for p in ("list shipped", "list shipping", "shipments")):
        return sql

    if re.search(r"shipping_id|order_id", sql, re.IGNORECASE):
        return sql

    return re.sub(
        r"(?i)^select\s+.*?\s+from",
        "SELECT Shippings.shipping_id, Shippings.order_id, Shippings.status_text FROM",
        sql,
        count=1
    )


def enforce_required_joins(sql: str, constraints: dict) -> str:
    if "Shippings." in sql:
        if "Orders" in sql and not re.search(
            r"Orders\.order_id\s*=\s*Shippings\.order_id",
            sql,
            re.IGNORECASE
        ):
            raise ValueError("Invalid Orders → Shippings join")

    return sql

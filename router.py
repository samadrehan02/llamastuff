import re

def detect_schema(question: str, prev_schema: str | None = None) -> str | None:
    tokens = set(re.findall(r"[a-zA-Z_]+", question.lower()))

    commerce_keywords = {
        "customer", "customers",
        "order", "orders", "ordered", "bought", "purchase", "purchases",
        "shipping", "shippings", "shipment", "shipments",
        "delivered", "shipped", "pending",
        "item", "items"
    }

    hr_keywords = {
        "employee", "employees",
        "department", "departments",
        "salary", "designation"
    }

    commerce_hit = bool(tokens & commerce_keywords)
    hr_hit = bool(tokens & hr_keywords)

    if commerce_hit and not hr_hit:
        return "commerce"

    if hr_hit and not commerce_hit:
        return "hr"

    return prev_schema

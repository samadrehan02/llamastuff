import re
from rapidfuzz import process, fuzz
from app.util import protect_literals, restore_literals

SCHEMA_SYNONYMS = {
    "customer": "customers",
    "client": "customers",
    "order": "orders",
    "purchase": "orders",
    "shipping": "shippings",
    "shipment": "shippings",
}

STATUS_NORMALIZATION = {
    "delivered": "Delivered",
    "shipped": "Shipped",
    "pending": "Pending",
    "dispatched": "Dispatched",
}

COUNTRY_NORMALIZATION = {
    "usa": "USA",
    "us": "USA",
    "uk": "UK",
    "uae": "UAE",
}

def normalize_question(question: str) -> str:
    q = question.lower()
    q, protected = protect_literals(q)

    tokens = re.findall(r"\w+|\W+", q)
    out = []

    for tok in tokens:
        if not tok.isalpha():
            out.append(tok)
            continue

        if tok in SCHEMA_SYNONYMS:
            out.append(SCHEMA_SYNONYMS[tok])
            continue

        match, score, _ = process.extractOne(
            tok,
            SCHEMA_SYNONYMS.keys(),
            scorer=fuzz.ratio
        ) or (None, 0, None)

        out.append(SCHEMA_SYNONYMS[match] if score >= 85 else tok)

    q = "".join(out)

    for k, v in STATUS_NORMALIZATION.items():
        q = re.sub(rf"\b{k}\b", v, q, flags=re.IGNORECASE)

    for k, v in COUNTRY_NORMALIZATION.items():
        q = re.sub(rf"\b{k}\b", v, q, flags=re.IGNORECASE)

    return restore_literals(q, protected).strip()

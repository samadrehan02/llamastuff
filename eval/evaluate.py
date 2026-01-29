import json
import requests
import sqlite3
import os
import re

API_URL = "http://127.0.0.1:9000/generate_sql"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "test.db")
CASES_PATH = os.path.join(BASE_DIR, "eval_cases.json")
RESULTS_PATH = os.path.join(BASE_DIR, "eval_results.json")

def has_table_alias(sql: str) -> bool:
    keywords = {
        "where", "join", "on", "group", "order",
        "limit", "inner", "left", "right", "full",
        "cross", "union"
    }
    for m in re.finditer(
        r"\b(from|join)\s+([A-Za-z_][A-Za-z0-9_]*)\s+([A-Za-z_][A-Za-z0-9_]*)\b",
        sql,
        re.IGNORECASE
    ):
        alias = m.group(3).lower()
        if alias not in keywords:
            return True
    return False

import json
import requests
import sqlite3
import os
import re

API_URL = "http://127.0.0.1:9000/generate_sql"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "test.db")
CASES_PATH = os.path.join(BASE_DIR, "eval_cases.json")
RESULTS_PATH = os.path.join(BASE_DIR, "eval_results.json")


def has_table_alias(sql: str) -> bool:
    keywords = {
        "where", "join", "on", "group", "order",
        "limit", "inner", "left", "right", "full",
        "cross", "union"
    }
    for m in re.finditer(
        r"\b(from|join)\s+([A-Za-z_][A-Za-z0-9_]*)\s+([A-Za-z_][A-Za-z0-9_]*)\b",
        sql,
        re.IGNORECASE
    ):
        alias = m.group(3).lower()
        if alias not in keywords:
            return True
    return False

def has_unqualified_select(sql: str) -> bool:
    m = re.search(r"\bselect\s+(.*?)\s+from\b", sql, re.IGNORECASE)
    if not m:
        return False

    cols = [c.strip() for c in m.group(1).split(",")]
    for c in cols:
        if "(" in c or c.isdigit():
            continue
        if "." not in c:
            return True
    return False

def basic_rule_check(sql: str) -> str | None:
    if has_table_alias(sql):
        return "Table alias used"
    if has_unqualified_select(sql):
        return "Unqualified column in SELECT"
    return None

with open(CASES_PATH, "r", encoding="utf-8") as f:
    cases = json.load(f)

conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()

results = []
passed = 0

for case in cases:
    case_id = case["id"]
    role = case["role"]
    expected_intent = case.get("expected_intent", "sql")
    expected_error = case.get("expected_error")

    print(f"\nRunning case {case_id}...")

    session = requests.Session()
    last_response = None
    last_question = ""

    try:
        if "followup_of" not in case:
            session.post(API_URL, json={"question": "reset", "role": role})

        turns = case.get("conversation", [case["question"]])

        for turn in turns:
            last_question = turn

            r = session.post(
                API_URL,
                json={"question": turn, "role": role},
                timeout=30
            )

            last_response = r

            if r.status_code >= 400:
                raise RuntimeError(f"API_ERROR: {r.text}")

        data = last_response.json()

        if "intent" not in data:
            raise RuntimeError("Missing intent in response")

        intent = data["intent"]

        if expected_intent == "error":
            if intent != "error":
                raise RuntimeError(
                    f"Intent mismatch: expected error, got {intent}"
                )
            passed += 1
            results.append({
                "id": case_id,
                "question": last_question,
                "status": "pass",
                "intent": "error"
            })
            print("PASS (error)")
            continue

        if intent == "reset":
            passed += 1
            results.append({
                "id": case_id,
                "status": "pass",
                "intent": "reset"
            })
            print("PASS")
            continue

        if expected_intent == "explain":
            if intent != "explain":
                raise RuntimeError(
                    f"Intent mismatch: expected explain, got {intent}"
                )
        elif expected_intent == "chat":
            if intent != "chat":
                raise RuntimeError(
                    f"Intent mismatch: expected chat, got {intent}"
                )
        else:
            if intent != expected_intent:
                raise RuntimeError(
                    f"Intent mismatch: expected {expected_intent}, got {intent}"
                )

        if intent in ("chat", "explain"):
            passed += 1
            results.append({
                "id": case_id,
                "question": last_question,
                "status": "pass",
                "intent": intent
            })
            print("PASS")
            continue

        sql = data.get("sql")
        if not sql:
            raise RuntimeError("No SQL returned")

        rule_error = basic_rule_check(sql)
        if rule_error:
            raise RuntimeError(rule_error)

        try:
            cur.execute(sql)
            cur.fetchall()
        except sqlite3.Error as e:
            raise RuntimeError(f"SQLite error: {e}")

        passed += 1
        results.append({
            "id": case_id,
            "question": last_question,
            "status": "pass",
            "sql": sql
        })
        print("PASS")

    except Exception as e:
        results.append({
            "id": case_id,
            "question": last_question,
            "status": "fail",
            "error": str(e)
        })
        print("FAIL")



total = len(results)
accuracy = (passed / total) * 100 if total else 0.0

print("\nFINAL RESULTS")
print(f"Passed: {passed}/{total}")
print(f"Accuracy: {accuracy:.2f}%")

with open(RESULTS_PATH, "w", encoding="utf-8") as f:
    json.dump(results, f, indent=2)

conn.close()

def basic_rule_check(sql: str) -> str | None:
    if has_table_alias(sql):
        return "Table alias used"
    if has_unqualified_select(sql):
        return "Unqualified column in SELECT"
    return None

with open(CASES_PATH, "r", encoding="utf-8") as f:
    cases = json.load(f)

conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()

results = []
passed = 0

for case in cases:
    case_id = case["id"]
    role = case["role"]
    expected_intent = case.get("expected_intent", "sql")
    expected_error = case.get("expected_error")

    print(f"\nRunning case {case_id}...")

    session = requests.Session()
    last_response = None
    last_question = ""

    try:
        if "followup_of" not in case:
            session.post(API_URL, json={"question": "reset", "role": role})

        turns = case.get("conversation", [case["question"]])

        for turn in turns:
            last_question = turn

            r = session.post(
                API_URL,
                json={"question": turn, "role": role},
                timeout=30
            )

            last_response = r

            if r.status_code >= 400:
                raise RuntimeError(f"API_ERROR: {r.text}")

        data = last_response.json()

        if "intent" not in data:
            raise RuntimeError("Missing intent in response")

        intent = data["intent"]

        if expected_error:
            if intent != "error":
                raise RuntimeError(
                    f"Expected error '{expected_error}', got intent={intent}"
                )
            passed += 1
            results.append({
                "id": case_id,
                "question": last_question,
                "status": "pass",
                "note": f"Correct error: {expected_error}"
            })
            print("PASS (expected error)")
            continue

        if intent == "reset":
            passed += 1
            results.append({
                "id": case_id,
                "status": "pass",
                "intent": "reset"
            })
            print("PASS")
            continue

        if expected_intent in ("chat", "explain"):
            if intent not in ("chat", "explain"):
                raise RuntimeError(
                    f"Intent mismatch: expected {expected_intent}, got {intent}"
                )

        else:
            if intent != expected_intent:
                raise RuntimeError(
                    f"Intent mismatch: expected {expected_intent}, got {intent}"
                )

        if intent in ("chat", "explain"):
            passed += 1
            results.append({
                "id": case_id,
                "question": last_question,
                "status": "pass",
                "intent": intent
            })
            print("PASS")
            continue

        sql = data.get("sql")
        if not sql:
            raise RuntimeError("No SQL returned")

        rule_error = basic_rule_check(sql)
        if rule_error:
            raise RuntimeError(rule_error)

        try:
            cur.execute(sql)
            cur.fetchall()
        except sqlite3.Error as e:
            raise RuntimeError(f"SQLite error: {e}")

        passed += 1
        results.append({
            "id": case_id,
            "question": last_question,
            "status": "pass",
            "sql": sql
        })
        print("PASS")

    except Exception as e:
        results.append({
            "id": case_id,
            "question": last_question,
            "status": "fail",
            "error": str(e)
        })
        print("FAIL")

total = len(results)
accuracy = (passed / total) * 100 if total else 0.0

print("\nFINAL RESULTS")
print(f"Passed: {passed}/{total}")
print(f"Accuracy: {accuracy:.2f}%")

with open(RESULTS_PATH, "w", encoding="utf-8") as f:
    json.dump(results, f, indent=2)

conn.close()
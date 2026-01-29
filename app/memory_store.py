import chromadb
from chromadb.config import Settings
from uuid import uuid4
from typing import List

CHROMA_PATH = "./chroma_db"

_client = chromadb.Client(
    Settings(
        persist_directory=CHROMA_PATH,
        anonymized_telemetry=False,
    )
)

sql_success = _client.get_or_create_collection(
    name="sql_success",
    metadata={"hnsw:space": "cosine"},
)

sql_corrections = _client.get_or_create_collection(
    name="sql_corrections",
    metadata={"hnsw:space": "cosine"},
)

user_facts = _client.get_or_create_collection(
    name="user_facts",
    metadata={"hnsw:space": "cosine"},
)

def store_sql_success(
    question: str,
    sql: str,
    schema: str,
    role: str,
):
    sql_success.add(
        ids=[str(uuid4())],
        documents=[question],
        metadatas=[{
            "sql": sql,
            "schema": schema,
            "role": role,
        }],
    )


def store_sql_correction(
    error: str,
    correction: str,
    schema: str,
):
    sql_corrections.add(
        ids=[str(uuid4())],
        documents=[error],
        metadatas=[{
            "correction": correction,
            "schema": schema,
        }],
    )


def store_user_fact(user_id: str, text: str):
    user_facts.add(
        ids=[str(uuid4())],
        documents=[text],
        metadatas=[{
            "user_id": user_id,
        }],
    )

def retrieve_sql_examples(
    question: str,
    schema: str,
    role: str,
    k: int = 3,
    max_distance: float = 0.20,
) -> List[str]:
    try:
        res = sql_success.query(
            query_texts=[question],
            n_results=k,
            where={
                "$and": [
                    {"schema": schema},
                    {"role": role},
                ]
            },
        )
    except Exception:
        return []

    out: List[str] = []
    distances = res.get("distances", [[]])[0]
    metas = res.get("metadatas", [[]])[0]

    for d, m in zip(distances, metas):
        if d is not None and d <= max_distance:
            sql = m.get("sql")
            if sql:
                out.append(sql)

    return out


def retrieve_sql_corrections(
    schema: str,
    k: int = 3,
    max_distance: float = 0.15,
) -> List[str]:
    try:
        res = sql_corrections.query(
            query_texts=["sql error"],
            n_results=k,
            where={"schema": schema},
        )
    except Exception:
        return []

    out: List[str] = []
    distances = res.get("distances", [[]])[0]
    metas = res.get("metadatas", [[]])[0]

    for d, m in zip(distances, metas):
        if d is not None and d <= max_distance:
            correction = m.get("correction")
            if correction:
                out.append(correction)

    return out


def retrieve_user_facts(
    user_id: str,
    k: int = 5,
    max_distance: float = 0.35,
) -> List[str]:
    try:
        res = user_facts.query(
            query_texts=["user profile"],
            n_results=k,
            where={"user_id": user_id},
        )
    except Exception:
        return []

    out: List[str] = []
    distances = res.get("distances", [[]])[0]
    docs = res.get("documents", [[]])[0]

    for d, doc in zip(distances, docs):
        if d is not None and d <= max_distance:
            out.append(doc)

    return out
import chromadb
from chromadb.config import Settings
from uuid import uuid4

CHROMA_PATH = "./chroma_db"

client = chromadb.PersistentClient(
    path=CHROMA_PATH,
    settings=Settings(anonymized_telemetry=False)
)

user_profile = client.get_or_create_collection(
    name="user_profile",
    metadata={"hnsw:space": "cosine"}
)

sql_success = client.get_or_create_collection(
    name="sql_success",
    metadata={"hnsw:space": "cosine"}
)

sql_failures = client.get_or_create_collection(
    name="sql_failures",
    metadata={"hnsw:space": "cosine"}
)

session_summaries = client.get_or_create_collection(
    name="session_summaries",
    metadata={"hnsw:space": "cosine"}
)

def store_user_fact(user_id: str, text: str):
    user_profile.add(
        ids=[str(uuid4())],
        documents=[text],
        metadatas=[{
            "type": "user_fact",
            "user_id": str(user_id)
        }]
    )

def store_sql_success(question: str, sql: str, schema: str, role: str):
    doc = f"Question: {question}\nSQL: {sql}"
    sql_success.add(
        ids=[str(uuid4())],
        documents=[doc],
        metadatas=[{
            "type": "sql_success",
            "schema": schema,
            "role": role
        }]
    )

def store_sql_correction(error: str, correction: str, schema: str):
    doc = f"Error: {error}\nCorrect usage: {correction}"
    sql_failures.add(
        ids=[str(uuid4())],
        documents=[doc],
        metadatas=[{
            "type": "sql_correction",
            "schema": schema
        }]
    )

def store_session_summary(user_id: str, summary: str):
    session_summaries.add(
        ids=[str(uuid4())],
        documents=[summary],
        metadatas=[{
            "type": "session_summary",
            "user_id": str(user_id)
        }]
    )

def retrieve_user_facts(user_id: str, k: int = 10) -> list[str]:
    res = user_profile.query(
        query_texts=["user facts"],
        where={
            "$and": [
                {"user_id": str(user_id)},
                {"type": "user_fact"}
            ]
        },
        n_results=k
    )
    return res["documents"][0] if res["documents"] else []

def retrieve_sql_examples(question: str, schema: str, role: str, k: int = 3) -> list[str]:
    res = sql_success.query(
        query_texts=[question],
        where={
            "$and": [
                {"schema": schema},
                {"role": role}
            ]
        },
        n_results=k
    )
    return res["documents"][0] if res["documents"] else []

def retrieve_sql_corrections(schema: str, k: int = 2) -> list[str]:
    res = sql_failures.query(
        query_texts=[f"{schema} sql error"],
        where={"schema": schema},
        n_results=k
    )
    return res["documents"][0] if res["documents"] else []
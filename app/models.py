from pydantic import BaseModel

class Query(BaseModel):
    question: str
    role: str
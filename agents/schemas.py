from typing import Literal

from pydantic import BaseModel, Field


class RewrittenQuery(BaseModel):
    rewritten_query: str = Field(min_length=1, description="A standalone version of the latest user query.")


class RouteDecision(BaseModel):
    agent: Literal["return_agent", "query_agent"]
    reason: str = Field(min_length=1)

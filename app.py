"""Every turn follows the same path: rewrite -> route -> specialist."""

import json
from collections.abc import Callable

from agents import (create_orchestrator, create_query_agent, create_query_rewriter,
                    create_return_agent)
from agents.schemas import RewrittenQuery, RouteDecision
from model_config import create_model_factory
from tools import JsonRepository, OrderTools, ReturnService, ReturnTools
from tools.repository import normalize_email


class SupportApplication:
    def __init__(self, user_email: str, repository: JsonRepository | None = None,
                 model_factory: Callable | None = None, today: Callable | None = None):
        self.user_email = normalize_email(user_email)
        self.repository = repository or JsonRepository()
        self.return_tools = ReturnTools(ReturnService(self.repository, today), self.user_email)
        factory = model_factory or create_model_factory()
        self.query_rewriter = create_query_rewriter(factory())
        self.orchestrator = create_orchestrator(factory())
        self.return_agent = create_return_agent(factory(), self.return_tools)
        self.query_agent = create_query_agent(factory(), OrderTools(self.repository, self.user_email))
        self.history: list[dict[str, str]] = []
        self.last_route: str | None = None
        self.last_rewritten_query: str | None = None

    @property
    def return_item_choices(self) -> list[dict]:
        return [] if self.return_tools.selected_item else self.return_tools.item_choices

    @staticmethod
    def _ask(agent, context: dict):
        # The application owns history; provide exactly one copy to each agent.
        agent.messages.clear()
        return agent(json.dumps(context))

    def _record(self, message: str, response: str) -> str:
        self.history.extend([{"role": "user", "content": message},
                             {"role": "assistant", "content": response}])
        return response

    def chat(self, message: str) -> str:
        if not isinstance(message, str) or not message.strip():
            raise ValueError("Enter a nonempty message.")
        self.return_tools.begin_turn(message)
        context = {
            "session_email": self.user_email,
            "current_date": str(self.return_tools.service.today()),
            "conversation_history": self.history,
            "latest_user_message": message,
            "return_items": self.return_item_choices,
            "selected_return_item": self.return_tools.selected_item,
            "pending_return_quote": self.return_tools.pending_quote,
            "last_return_request": self.return_tools.last_submission,
        }
        try:
            rewritten = self._ask(self.query_rewriter, context).structured_output
            if not isinstance(rewritten, RewrittenQuery):
                raise RuntimeError("query_rewriter did not return a valid rewritten query.")
            route = self._ask(self.orchestrator, {"rewritten_query": rewritten.rewritten_query}).structured_output
            if not isinstance(route, RouteDecision):
                raise RuntimeError("orchestrator did not return a valid route.")
            self.last_rewritten_query = rewritten.rewritten_query
            self.last_route = route.agent
            specialist = self.return_agent if route.agent == "return_agent" else self.query_agent
            response = str(self._ask(specialist, {**context, "rewritten_query": rewritten.rewritten_query})).strip()
            self.return_tools.mark_quote_displayed(response)
            return self._record(message, response)
        except Exception:
            self.return_tools.discard_quote()
            raise

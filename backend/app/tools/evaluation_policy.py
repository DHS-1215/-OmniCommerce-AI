"""Server-owned evaluation guard; unknown tools are not permitted."""
from contextvars import ContextVar
from functools import wraps

evaluation_active = ContextVar("agent_evaluation_active", default=False)

READ_ONLY_TOOLS = frozenset({
    "get_order_detail", "list_orders", "get_sku_detail", "get_product_detail",
    "list_product_skus", "list_product_reviews", "list_products",
    "get_aftersale_detail", "list_aftersales", "rag_policy_ask",
})
WRITE_TOOLS = frozenset({"create_aftersale_ticket", "create_customer_service_ticket"})

# Keys are concrete tool implementations; unlisted methods and classes fail closed.
READ_ONLY_METHODS = {
    "ProductTools": {"list_products", "get_product_detail", "list_product_skus", "get_sku_detail", "list_product_reviews"},
    "OrderTools": {"list_orders", "get_order_detail"},
    "AftersaleTools": {"list_aftersales", "get_aftersale_detail"},
    "TicketTools": {"list_tickets", "get_ticket_detail"},
    "KnowledgeTools": {"search_knowledge", "ask_policy"},
    "RecommendationTools": {"parse_user_need", "recall_product_candidates", "compare_product_skus", "ask_shopping_knowledge"},
    # SQL Guard uses textual checks and cannot prove arbitrary SQL is side-effect free.
    "BITools": {"list_metrics", "get_metric_definition", "build_metric_query", "guard_sql"},
}
DENIED_METHODS = {
    "AftersaleTools": {"create_aftersale_ticket"},
    "TicketTools": {"create_customer_service_ticket"},
    "BITools": {"execute_readonly_sql"},
}


def evaluation_scope(fn):
    @wraps(fn)
    async def wrapped(*args, **kwargs):
        token = evaluation_active.set(True)
        try:
            return await fn(*args, **kwargs)
        finally:
            evaluation_active.reset(token)
    return wrapped


def tool_allowed(name: str) -> bool:
    return not evaluation_active.get() or name in READ_ONLY_TOOLS


def evaluation_tools(tool):
    if not evaluation_active.get():
        return tool

    class GuardedTool:
        def __getattr__(self, name):
            if name in READ_ONLY_METHODS.get(type(tool).__name__, set()):
                return getattr(tool, name)

            async def denied(*args, **kwargs):
                from app.tools.base import ToolResult
                return ToolResult.fail(name, "EVALUATION_TOOL_FORBIDDEN", "Evaluation tool is not permitted")
            return denied

    return GuardedTool()

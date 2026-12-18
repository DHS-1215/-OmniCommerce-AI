"""Customer-service write outcomes across answer and audit boundaries."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from app.agents.customer_service import nodes, service
from app.core.exceptions import base_app_exception_handler
from app.schemas.agent import CustomerServiceChatRequest
from app.services.agent_log_transaction import AgentAuditError
from app.tools.base import ToolResult


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.parametrize("name", ["create_customer_service_ticket", "create_aftersale_ticket"])
@pytest.mark.parametrize("status,expected", [("UNKNOWN", "不要重复提交"), ("COMMITTED", "已提交"), ("NOT_COMMITTED", "未提交")])
def test_fallback_uses_business_outcome_before_handoff(name, status, expected):
    state = {"handoff_required": True, "tool_results": [{"tool_name": name, "success": False, "business_commit_status": status}]}
    answer = nodes._build_fallback_answer(state)
    assert expected in answer
    assert "已经为你转人工" not in answer


def test_fallback_preserves_multiple_outcomes():
    state = {"tool_results": [{"tool_name": "create_customer_service_ticket", "business_commit_status": "COMMITTED"}, {"tool_name": "create_aftersale_ticket", "business_commit_status": "UNKNOWN"}]}
    answer = nodes._build_fallback_answer(state)
    assert "客服工单已提交" in answer and "售后单的操作结果暂时无法确认" in answer


@pytest.mark.anyio
@pytest.mark.parametrize("name", ["create_customer_service_ticket", "create_aftersale_ticket"])
@pytest.mark.parametrize("status,expected", [("COMMITTED", "已提交"), ("NOT_COMMITTED", "未提交"), ("UNKNOWN", "不要重复提交")])
async def test_real_answer_node_fallback_after_model_error(monkeypatch, name, status, expected):
    async def fail(*args, **kwargs): raise ValueError("model unavailable")
    monkeypatch.setattr(nodes, "render_agent_prompt", fail)
    step = SimpleNamespace(id=uuid4())
    steps = SimpleNamespace(create_step=AsyncMock(return_value=step), mark_success=AsyncMock())
    state = {"tenant_id": uuid4(), "agent_task_id": uuid4(), "handoff_required": True, "metadata": {}, "tool_results": [{"tool_name": name, "success": False, "business_commit_status": status}]}
    result = await nodes.generate_answer_node(state, db=None, prompt_service=None, model_gateway=None, step_log_service=steps)
    assert expected in result["answer"] and "已经为你转人工" not in result["answer"]


@pytest.mark.anyio
async def test_service_audit_error_has_per_invocation_outcomes(monkeypatch):
    step = SimpleNamespace(id=uuid4())
    step_service = SimpleNamespace(create_step=AsyncMock(return_value=step), mark_success=AsyncMock(), mark_failed=AsyncMock())
    monkeypatch.setattr(nodes, "AgentStepLogService", lambda **kwargs: step_service)
    logs = SimpleNamespace(session_factory=object(), create_tool_call_log=AsyncMock())
    barrier = asyncio.Event()
    count = 0

    def build(**kwargs):
        class Workflow:
            async def ainvoke(self, state):
                nonlocal count
                state["agent_task_id"] = uuid4()
                status = "COMMITTED" if state["session_id"] == "one" else "UNKNOWN"
                result = ToolResult.ok("create_customer_service_ticket")
                result.business_commit_status = status
                await nodes.call_tool_with_log(state, tool_call_log_service=logs, tool_name=result.tool_name, tool_type="ticket", tool_input={}, tool_func=AsyncMock(return_value=result))
                count += 1
                if count == 2: barrier.set()
                await barrier.wait()
                raise AgentAuditError("outer audit") from ValueError("database failure")
        return Workflow()

    monkeypatch.setattr(service, "build_customer_service_workflow", build)
    async def execute(name):
        request = CustomerServiceChatRequest(tenant_id=uuid4(), session_id=name, message="hello")
        with pytest.raises(AgentAuditError) as caught:
            await service.CustomerServiceAgentService(SimpleNamespace(info={})).chat(request=request)
        response = await base_app_exception_handler(SimpleNamespace(state=SimpleNamespace(request_id=None)), caught.value)
        return caught.value, response.body.decode()

    one, two = await asyncio.gather(execute("one"), execute("two"))
    assert one[0].data["write_tool_outcomes"][0]["business_commit_status"] == "COMMITTED"
    assert two[0].data["write_tool_outcomes"][0]["business_commit_status"] == "UNKNOWN"
    assert "COMMITTED" in one[1] and "UNKNOWN" not in one[1]
    assert "UNKNOWN" in two[1] and "COMMITTED" not in two[1]
    assert isinstance(one[0].__cause__, AgentAuditError)
    assert isinstance(one[0].__cause__.__cause__, ValueError)


@pytest.mark.anyio
@pytest.mark.parametrize("phase,status,multiple", [
    ("aftersale", "COMMITTED", False), ("handoff", "COMMITTED", False),
    ("answer", "COMMITTED", False), ("terminal", "COMMITTED", False),
    ("aftersale", "UNKNOWN", False), ("aftersale", "UNKNOWN", True),
])
async def test_real_nodes_preserve_write_outcomes_on_later_audit_failure(monkeypatch, phase, status, multiple):
    from app.agents.customer_service.intents import CustomerServiceIntent
    original = AgentAuditError("node audit failed")
    original.__cause__ = ValueError("audit storage failed")
    step = SimpleNamespace(id=uuid4())
    internal = SimpleNamespace(create_step=AsyncMock(return_value=step), mark_success=AsyncMock(), mark_failed=AsyncMock())
    monkeypatch.setattr(nodes, "AgentStepLogService", lambda **kwargs: internal)
    calls, effects = [], []
    async def tool_result(name, result_status):
        calls.append(name)
        if result_status == "COMMITTED": effects.append(name)
        result = ToolResult.ok(name)
        result.business_commit_status = result_status
        return result
    async def after_call(**kwargs): return await tool_result("create_aftersale_ticket", status)
    async def ticket_call(**kwargs): return await tool_result("create_customer_service_ticket", "COMMITTED" if multiple else status)
    after = SimpleNamespace(create_aftersale_ticket=AsyncMock(side_effect=after_call))
    ticket = SimpleNamespace(create_customer_service_ticket=AsyncMock(side_effect=ticket_call))
    logs = SimpleNamespace(session_factory=object(), create_tool_call_log=AsyncMock())
    steps = SimpleNamespace(create_step=AsyncMock(return_value=step), mark_success=AsyncMock(), mark_failed=AsyncMock())
    async def fail_step(**kwargs): raise original
    if phase in {"aftersale", "handoff", "answer"}: steps.mark_success.side_effect = fail_step
    tasks = SimpleNamespace(get_by_id=AsyncMock(return_value=object()), mark_success=AsyncMock(side_effect=original), mark_failed=AsyncMock(side_effect=original), mark_handoff_required=AsyncMock(side_effect=original))

    async def prepared_after(state):
        state.update(intent=CustomerServiceIntent.AFTERSALE_APPLY, user_no="user", context={"order_no": "O1", "order_item_id": str(uuid4()), "after_sale_type": "refund", "reason": "test"})
        return await nodes.aftersale_tool_node(state, aftersale_tools=after, step_log_service=steps, tool_call_log_service=logs)
    async def prepared_ticket(state):
        state["message"] = "我要投诉"
        return await nodes.handoff_tool_node(state, ticket_tools=ticket, step_log_service=steps, tool_call_log_service=logs)

    def build(**kwargs):
        class Workflow:
            async def ainvoke(self, state):
                state["agent_task_id"] = uuid4()
                if multiple:
                    steps.mark_success.side_effect = None
                    await prepared_ticket(state)
                    steps.mark_success.side_effect = fail_step
                if phase == "handoff": await prepared_ticket(state)
                else:
                    if phase in {"answer", "terminal"}: steps.mark_success.side_effect = None
                    await prepared_after(state)
                    if phase == "answer":
                        steps.create_step.side_effect = original
                        await nodes.generate_answer_node(state, db=None, prompt_service=None, model_gateway=None, step_log_service=steps)
                    if phase == "terminal": await nodes.finalize_task_node(state, agent_task_service=tasks)
        return Workflow()

    monkeypatch.setattr(service, "build_customer_service_workflow", build)
    request = CustomerServiceChatRequest(tenant_id=uuid4(), session_id="s", message="refund")
    with pytest.raises(AgentAuditError) as caught:
        await service.CustomerServiceAgentService(SimpleNamespace(info={})).chat(request=request)
    outcomes = caught.value.data["write_tool_outcomes"]
    expected_name = "create_customer_service_ticket" if phase == "handoff" else "create_aftersale_ticket"
    assert outcomes[-1]["tool_name"] == expected_name and outcomes[-1]["business_commit_status"] == status
    if multiple: assert outcomes[0]["business_commit_status"] == "COMMITTED" and len(outcomes) == 2
    assert caught.value.__cause__ is original and isinstance(original.__cause__, ValueError)
    response = await base_app_exception_handler(SimpleNamespace(state=SimpleNamespace(request_id=None)), caught.value)
    assert response.status_code == 503 and status in response.body.decode()
    assert calls.count(expected_name) == 1
    assert bool(effects) == (status == "COMMITTED" or multiple)


@pytest.mark.anyio
async def test_concurrent_real_aftersale_nodes_isolate_audit_response(monkeypatch):
    from app.agents.customer_service.intents import CustomerServiceIntent
    events = {name: asyncio.Event() for name in ("one", "two")}
    step = SimpleNamespace(id=uuid4())
    internal = SimpleNamespace(create_step=AsyncMock(return_value=step), mark_success=AsyncMock(), mark_failed=AsyncMock())
    monkeypatch.setattr(nodes, "AgentStepLogService", lambda **kwargs: internal)
    logs = SimpleNamespace(session_factory=object(), create_tool_call_log=AsyncMock())
    def build(**kwargs):
        class Workflow:
            async def ainvoke(self, state):
                name = state["session_id"]
                status = "COMMITTED" if name == "one" else "UNKNOWN"
                state.update(agent_task_id=uuid4(), intent=CustomerServiceIntent.AFTERSALE_APPLY, user_no="user", context={"order_no": "O1", "order_item_id": str(uuid4()), "reason": "test"})
                async def write(**kwargs):
                    events[name].set()
                    await events["two" if name == "one" else "one"].wait()
                    result = ToolResult.ok("create_aftersale_ticket")
                    result.business_commit_status = status
                    return result
                async def fail(**kwargs): raise AgentAuditError("step") from ValueError(name)
                steps = SimpleNamespace(create_step=AsyncMock(return_value=step), mark_success=AsyncMock(side_effect=fail), mark_failed=AsyncMock())
                await nodes.aftersale_tool_node(state, aftersale_tools=SimpleNamespace(create_aftersale_ticket=write), step_log_service=steps, tool_call_log_service=logs)
        return Workflow()
    monkeypatch.setattr(service, "build_customer_service_workflow", build)
    async def invoke(name):
        with pytest.raises(AgentAuditError) as error:
            await service.CustomerServiceAgentService(SimpleNamespace(info={})).chat(request=CustomerServiceChatRequest(tenant_id=uuid4(), session_id=name, message="refund"))
        response = await base_app_exception_handler(SimpleNamespace(state=SimpleNamespace(request_id=None)), error.value)
        return error.value.data, response.body.decode()
    one, two = await asyncio.gather(invoke("one"), invoke("two"))
    assert one[0]["write_tool_outcomes"][0]["business_commit_status"] == "COMMITTED"
    assert two[0]["write_tool_outcomes"][0]["business_commit_status"] == "UNKNOWN"
    assert "COMMITTED" in one[1] and "UNKNOWN" not in one[1]
    assert "UNKNOWN" in two[1] and "COMMITTED" not in two[1]


@pytest.mark.anyio
@pytest.mark.parametrize("outcomes", [
    [("create_customer_service_ticket", "COMMITTED")],
    [("create_aftersale_ticket", "COMMITTED")],
    [("create_aftersale_ticket", "UNKNOWN")],
    [("create_customer_service_ticket", "COMMITTED"), ("create_aftersale_ticket", "UNKNOWN")],
])
async def test_route_response_validation_error_preserves_outcomes(monkeypatch, outcomes):
    import json
    from app.api.v1.agents import customer_service_chat
    from app.agents.customer_service.write_outcomes import record_outcome
    from app.core.exceptions import BaseAppException
    from app.core.auth_dependencies import CurrentUser
    calls = []
    def build(**kwargs):
        class Workflow:
            async def ainvoke(self, state):
                for name, status in outcomes:
                    calls.append(name)
                    result = ToolResult.ok(name)
                    result.business_commit_status = status
                    record_outcome(result)
                state["citations"] = [{"document_id": "not-a-uuid"}]
                return state
        return Workflow()
    monkeypatch.setattr(service, "build_customer_service_workflow", build)
    tenant = uuid4()
    user = CurrentUser(uuid4(), uuid4(), "u", "name", tenant, "operator")
    request = SimpleNamespace(headers={"Idempotency-Key": "stable-key"}, state=SimpleNamespace(request_id="r"))
    with pytest.raises(BaseAppException) as caught:
        await customer_service_chat(payload=CustomerServiceChatRequest(tenant_id=tenant, session_id="s", message="x"), request=request, db=SimpleNamespace(info={}), current_user=user)
    response = await base_app_exception_handler(request, caught.value)
    body = json.loads(response.body)
    assert response.status_code == 500 and body["code"] == "INTERNAL_SERVER_ERROR"
    assert [(item["tool_name"], item["business_commit_status"]) for item in body["data"]["write_tool_outcomes"]] == outcomes
    assert caught.value.__cause__ is not None and "not-a-uuid" not in response.body.decode()
    assert calls == [name for name, _ in outcomes]


@pytest.mark.anyio
async def test_response_failure_without_writes_remains_original(monkeypatch):
    from pydantic import ValidationError
    def build(**kwargs):
        class Workflow:
            async def ainvoke(self, state):
                state["citations"] = [{"document_id": "not-a-uuid"}]
                return state
        return Workflow()
    monkeypatch.setattr(service, "build_customer_service_workflow", build)
    with pytest.raises(ValidationError):
        await service.CustomerServiceAgentService(SimpleNamespace(info={})).chat(request=CustomerServiceChatRequest(tenant_id=uuid4(), session_id="s", message="x"))


@pytest.mark.anyio
async def test_json_serialization_failure_retains_committed(monkeypatch):
    from app.agents.customer_service.write_outcomes import record_outcome
    from app.core.exceptions import BaseAppException
    def build(**kwargs):
        class Workflow:
            async def ainvoke(self, state):
                result = ToolResult.ok("create_customer_service_ticket")
                result.business_commit_status = "COMMITTED"
                record_outcome(result)
                state["metadata"] = {"non_json": object()}
                return state
        return Workflow()
    monkeypatch.setattr(service, "build_customer_service_workflow", build)
    with pytest.raises(BaseAppException) as caught:
        await service.CustomerServiceAgentService(SimpleNamespace(info={})).chat(request=CustomerServiceChatRequest(tenant_id=uuid4(), session_id="s", message="x"))
    assert caught.value.data["write_tool_outcomes"][0]["business_commit_status"] == "COMMITTED"
    assert caught.value.__cause__ is not None

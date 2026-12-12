def test_list_prompt_templates(prompt_client) -> None:
    response = prompt_client.get(
        "/api/v1/prompts",
        params={
            "tenant_id": prompt_client.tenant,
            "page": 1,
            "page_size": 100,
        },
    )


    assert response.status_code == 200
    body = response.json()

    assert body["success"] is True
    assert body["code"] == "OK"
    assert body["request_id"] is not None

    data = body["data"]
    assert data["total"] >= 1
    assert isinstance(data["items"], list)

    template_keys = {item["template_key"] for item in data["items"]}
    assert "cs_intent_default" in template_keys


def test_get_active_prompt_by_scene(prompt_client) -> None:
    response = prompt_client.get(
        "/api/v1/prompts/by-scene/customer_service_intent/active",
        params={"tenant_id": prompt_client.tenant},
    )

    assert response.status_code == 200
    body = response.json()

    assert body["success"] is True
    assert body["code"] == "OK"

    data = body["data"]
    assert data["template"]["template_key"] == "cs_intent_default"
    assert data["template"]["scene"] == "customer_service_intent"
    assert data["version"]["version"] >= 1
    assert data["version"]["status"] == "active"
    assert data["version"]["is_active"] is True


def test_render_prompt_success(prompt_client) -> None:
    response = prompt_client.post(
        "/api/v1/prompts/render",
        json={
            "tenant_id": prompt_client.tenant,
            "scene": "customer_service_intent",
            "variables": {
                "user_message": "我的订单什么时候发货？",
                "conversation_summary": "",
            },
        },
    )

    assert response.status_code == 200
    body = response.json()

    assert body["success"] is True
    assert body["code"] == "OK"

    data = body["data"]
    assert data["template_key"] == "cs_intent_default"
    assert data["scene"] == "customer_service_intent"
    assert data["version"] >= 1
    assert data["template_id"]
    assert data["version_id"]
    assert "我的订单什么时候发货？" in data["rendered_content"]
    assert "{{user_message}}" not in data["rendered_content"]
    assert "{{conversation_summary}}" not in data["rendered_content"]


def test_render_prompt_missing_variable(prompt_client) -> None:
    response = prompt_client.post(
        "/api/v1/prompts/render",
        json={
            "tenant_id": prompt_client.tenant,
            "scene": "customer_service_intent",
            "variables": {
                "user_message": "我的订单什么时候发货？",
            },
        },
    )

    assert response.status_code == 400
    body = response.json()

    assert body["success"] is False
    assert body["code"] == "PROMPT_RENDER_VARIABLE_MISSING"
    assert "conversation_summary" in body["data"]["missing_variables"]
    assert body["request_id"] is not None
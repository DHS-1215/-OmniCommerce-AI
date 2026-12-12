from uuid import uuid4


def test_operator_should_be_rejected_by_admin_prompt_write_api(case_client):

    token = case_client.sign_in("operator")

    response = case_client.post(
        f"/api/v1/prompts/versions/{uuid4()}/activate",
        params={"tenant_id": case_client.tenant},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 403
    body = response.json()

    assert body["success"] is False
    assert body["code"] == "FORBIDDEN"


def test_viewer_should_be_rejected_by_admin_prompt_write_api(case_client):

    token = case_client.sign_in("viewer")

    response = case_client.post(
        f"/api/v1/prompts/versions/{uuid4()}/activate",
        params={"tenant_id": case_client.tenant},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 403
    body = response.json()

    assert body["success"] is False
    assert body["code"] == "FORBIDDEN"


def test_tenant_mismatch_should_be_rejected_when_auth_enabled(case_client):

    token = case_client.sign_in("admin")

    response = case_client.post(
        f"/api/v1/prompts/versions/{uuid4()}/activate",
        params={"tenant_id": str(uuid4())},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 403
    body = response.json()

    assert body["success"] is False
    assert body["code"] == "FORBIDDEN"
    assert body["message"] == "Tenant mismatch"


def test_admin_should_pass_rbac_before_business_not_found(case_client):

    token = case_client.sign_in("admin")

    response = case_client.post(
        f"/api/v1/prompts/versions/{uuid4()}/activate",
        params={"tenant_id": case_client.tenant},
        headers={"Authorization": f"Bearer {token}"},
    )

    # admin 权限和 tenant 校验已经通过，后续进入业务层。
    # dummy version 不存在，因此业务层应返回 404，而不是 401/403。
    assert response.status_code == 404
    body = response.json()

    assert body["success"] is False
    assert body["code"] == "PROMPT_VERSION_NOT_FOUND"

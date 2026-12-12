def test_login_should_return_access_token(case_client):
    response = case_client.post(
        "/api/v1/auth/login",
        json={
            "username": case_client.username("admin"),
            "password": case_client.login_password,
        },
    )

    assert response.status_code == 200
    body = response.json()

    assert body["success"] is True
    assert body["code"] == "OK"
    assert body["data"]["access_token"]
    assert body["data"]["token_type"] == "bearer"
    assert body["data"]["expires_in"] > 0
    assert body["data"]["user"]["username"] == case_client.username("admin")
    assert body["data"]["user"]["role"] == "admin"
    assert body["data"]["user"]["user_no"] == case_client.username("admin")
    assert body["data"]["user"]["tenant_id"] == case_client.tenant


def test_login_should_reject_wrong_password(case_client):
    response = case_client.post(
        "/api/v1/auth/login",
        json={
            "username": case_client.username("admin"),
            "password": "wrong-password",
        },
    )

    assert response.status_code == 401
    body = response.json()

    assert body["success"] is False
    assert body["code"] == "UNAUTHORIZED"


def test_auth_me_should_return_current_user(case_client):
    login_response = case_client.post(
        "/api/v1/auth/login",
        json={
            "username": case_client.username("admin"),
            "password": case_client.login_password,
        },
    )
    token = login_response.json()["data"]["access_token"]

    response = case_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    body = response.json()

    assert body["success"] is True
    assert body["data"]["user"]["username"] == case_client.username("admin")
    assert body["data"]["user"]["role"] == "admin"
    assert body["data"]["user"]["user_no"] == case_client.username("admin")
    assert body["data"]["user"]["tenant_id"] == case_client.tenant


def test_auth_me_should_reject_missing_token(case_client):
    response = case_client.get("/api/v1/auth/me")

    assert response.status_code == 401
    body = response.json()

    assert body["success"] is False
    assert body["code"] == "UNAUTHORIZED"

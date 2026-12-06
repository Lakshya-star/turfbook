def test_register_forces_user_role_and_blocks_duplicates(client):
    res = client.post(
        "/auth/register",
        json={
            "name": "Rahul",
            "email": "rahul@example.com",
            "password": "Password123",
            "role": "admin",  # must be ignored by server
        },
    )
    assert res.status_code == 201
    body = res.json()
    assert body["role"] == "user"
    assert "password_hash" not in body

    dup = client.post(
        "/auth/register",
        json={"name": "Rahul 2", "email": "RAHUL@example.com", "password": "Password123"},
    )
    assert dup.status_code == 409


def test_role_based_access_control(client, user_headers, admin_headers):
    # Missing token -> 401
    assert client.get("/auth/me").status_code == 401
    assert client.get("/admin/dashboard").status_code == 401

    # Regular user -> 200 on /auth/me, 403 on admin routes
    assert client.get("/auth/me", headers=user_headers).status_code == 200
    assert client.get("/admin/dashboard", headers=user_headers).status_code == 403
    assert (
        client.post(
            "/venues",
            headers=user_headers,
            json={
                "name": "Unauthorized Turf",
                "sport": "Cricket",
                "city": "Pune",
                "address": "1 Main Rd",
                "base_price": 800,
                "open_time": "06:00",
                "close_time": "22:00",
            },
        ).status_code
        == 403
    )

    # Admin -> 200 on admin routes
    assert client.get("/admin/dashboard", headers=admin_headers).status_code == 200

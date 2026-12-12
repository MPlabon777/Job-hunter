import httpx

from tests.conftest import register_and_login

PW = "correct horse battery"


async def test_register_login_me(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    r = await client.get("/api/v1/auth/me", headers=auth["headers"])
    assert r.status_code == 200 and r.json()["email"] == "jane@example.com"
    assert auth["refresh"]


async def test_register_rejects_duplicate_and_weak_password(client: httpx.AsyncClient) -> None:
    await register_and_login(client)
    r = await client.post("/api/v1/auth/register",
                          json={"email": "JANE@example.com", "password": PW})
    assert r.status_code == 409
    r = await client.post("/api/v1/auth/register", json={"email": "b@example.com",
                                                          "password": "short"})
    assert r.status_code == 422


async def test_login_failures_are_generic(client: httpx.AsyncClient) -> None:
    await register_and_login(client)
    wrong_pw = await client.post("/api/v1/auth/login",
                                 json={"email": "jane@example.com", "password": "nope"})
    unknown = await client.post("/api/v1/auth/login",
                                json={"email": "nobody@example.com", "password": "nope"})
    assert wrong_pw.status_code == unknown.status_code == 401
    assert wrong_pw.json() == unknown.json()


async def test_protected_routes_need_a_valid_token(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/profile")).status_code == 401
    r = await client.get("/api/v1/profile", headers={"Authorization": "Bearer garbage"})
    assert r.status_code == 401


async def test_refresh_rotates_and_reuse_revokes_family(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    first = auth["refresh"]
    client.cookies.clear()
    client.cookies.set("jh_refresh", first, path="/api/v1/auth")
    r = await client.post("/api/v1/auth/refresh")
    assert r.status_code == 200
    second = r.cookies.get("jh_refresh")
    assert second and second != first
    client.cookies.clear()
    # Presenting the old token again is treated as theft...
    r = await client.post("/api/v1/auth/refresh", cookies={"jh_refresh": first})
    assert r.status_code == 401
    client.cookies.clear()
    # ...and the newest token in the family stops working too.
    r = await client.post("/api/v1/auth/refresh", cookies={"jh_refresh": second})
    assert r.status_code == 401


async def test_logout_revokes_refresh(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    client.cookies.clear()
    client.cookies.set("jh_refresh", auth["refresh"], path="/api/v1/auth")
    r = await client.post("/api/v1/auth/logout")
    assert r.status_code == 204
    client.cookies.clear()
    client.cookies.set("jh_refresh", auth["refresh"], path="/api/v1/auth")
    r = await client.post("/api/v1/auth/refresh")
    assert r.status_code == 401

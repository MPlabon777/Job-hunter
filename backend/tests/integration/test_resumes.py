import httpx

from tests.conftest import register_and_login
from tests.fixtures.resumes import SAMPLE_TEXT_RESUME, build_docx_resume

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


async def _upload(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    r = await client.post("/api/v1/resumes", headers=headers,
                          files={"file": ("jane.docx", build_docx_resume(), DOCX)})
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def test_upload_parse_review_verify(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    h = auth["headers"]
    resume_id = await _upload(client, h)

    summary = (await client.post(f"/api/v1/resumes/{resume_id}/parse", headers=h)).json()
    assert summary["facts_by_kind"]["job"] == 2
    assert summary["facts_by_kind"]["bullet"] == 4
    assert "phone" in summary["profile_fields_filled"]

    profile = (await client.get("/api/v1/profile", headers=h)).json()
    assert profile["first_name"] == "Jane" and profile["location"] == "Austin, TX 78701"
    assert profile["linkedin_url"] == "https://linkedin.com/in/jane-tester"

    facts = (await client.get("/api/v1/profile/facts", headers=h)).json()
    assert facts and all(f["status"] == "extracted" for f in facts)

    skill = next(f for f in facts if f["kind"] == "skill")
    r = await client.patch(f"/api/v1/profile/facts/{skill['id']}", headers=h,
                           json={"payload": {**skill["payload"], "items": ["Playwright"]}})
    assert r.json()["status"] == "verified" and "[corrected by the user]" in r.json()["source_span"]

    bullet = next(f for f in facts if f["kind"] == "bullet")
    r = await client.patch(f"/api/v1/profile/facts/{bullet['id']}", headers=h,
                           json={"status": "rejected"})
    assert r.json()["status"] == "rejected"

    r = await client.post("/api/v1/profile/facts/verify-all", headers=h)
    assert r.json()["verified"] == len(facts) - 2
    statuses = {f["status"] for f in
                (await client.get("/api/v1/profile/facts", headers=h)).json()}
    assert statuses == {"verified", "rejected"}


async def test_reparse_keeps_reviewed_facts(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    h = auth["headers"]
    resume_id = await _upload(client, h)
    await client.post(f"/api/v1/resumes/{resume_id}/parse", headers=h)
    facts = (await client.get("/api/v1/profile/facts", headers=h)).json()
    job = next(f for f in facts if f["kind"] == "job")
    await client.patch(f"/api/v1/profile/facts/{job['id']}", headers=h, json={"status": "verified"})
    await client.post(f"/api/v1/resumes/{resume_id}/parse", headers=h)
    after = (await client.get("/api/v1/profile/facts", headers=h)).json()
    assert any(f["id"] == job["id"] and f["status"] == "verified" for f in after)
    assert sum(1 for f in after if f["kind"] == "job") == 3  # verified copy + fresh extraction


async def test_text_resume_and_download(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    data = SAMPLE_TEXT_RESUME.encode()
    r = await client.post("/api/v1/resumes", headers=auth["headers"],
                          files={"file": ("cv.txt", data, "text/plain")})
    resume = r.json()
    assert resume["content_type"] == "text/plain" and resume["size_bytes"] == len(data)
    r = await client.get(f"/api/v1/resumes/{resume['id']}/download", headers=auth["headers"])
    assert r.status_code == 200 and r.content == data


async def test_rejects_unsupported_and_oversized_files(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    r = await client.post("/api/v1/resumes", headers=auth["headers"],
                          files={"file": ("evil.docx", b"MZ\x90\x00binary", DOCX)})
    assert r.status_code == 422
    big = b"%PDF-" + b"0" * (10 * 1024 * 1024 + 1)
    r = await client.post("/api/v1/resumes", headers=auth["headers"],
                          files={"file": ("big.pdf", big, "application/pdf")})
    assert r.status_code == 422


async def test_corrupt_resume_records_parse_error(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    r = await client.post("/api/v1/resumes", headers=auth["headers"],
                          files={"file": ("broken.docx", b"PK\x03\x04not-a-zip", DOCX)})
    resume_id = r.json()["id"]
    r = await client.post(f"/api/v1/resumes/{resume_id}/parse", headers=auth["headers"])
    assert r.status_code == 422
    resume = (await client.get(f"/api/v1/resumes/{resume_id}", headers=auth["headers"])).json()
    assert resume["parse_error"]


async def test_delete_keeps_verified_facts(client: httpx.AsyncClient) -> None:
    auth = await register_and_login(client)
    h = auth["headers"]
    resume_id = await _upload(client, h)
    await client.post(f"/api/v1/resumes/{resume_id}/parse", headers=h)
    await client.post("/api/v1/profile/facts/verify-all", headers=h)
    r = await client.delete(f"/api/v1/resumes/{resume_id}", headers=h)
    assert r.status_code == 204
    assert (await client.get(f"/api/v1/resumes/{resume_id}", headers=h)).status_code == 404
    facts = (await client.get("/api/v1/profile/facts", headers=h)).json()
    assert facts and all(f["source_resume_id"] is None for f in facts)

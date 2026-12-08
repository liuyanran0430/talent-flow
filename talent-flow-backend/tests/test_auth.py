"""鉴权与权限：账密登录、token 校验、面试官数据范围与只读限制。"""

import pytest

from app.models import Candidate, Department, Job, ResumeInfo, User


def _login(client, username, password):
    return client.post("/auth/login", json={"username": username, "password": password})


# ---------- 登录 ----------

def test_login_success_returns_token_and_user(client, make_user):
    make_user(username="zhangsan", password="secret6", name="张三", role="hr")
    resp = _login(client, "zhangsan", "secret6")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["token"]
    assert data["user"]["username"] == "zhangsan"
    assert data["user"]["role"] == "hr"
    assert "password" not in data["user"] and "password_hash" not in data["user"]


def test_login_wrong_password_unified_message(client, make_user):
    make_user(username="zhangsan", password="secret6", role="hr")
    resp = _login(client, "zhangsan", "wrong-password")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "用户名或密码错误"
    # 用户不存在同样文案，不暴露账号存在性
    resp = _login(client, "nobody", "whatever1")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "用户名或密码错误"


def test_relogin_invalidates_previous_token(client, make_user):
    make_user(username="zhangsan", password="secret6", role="hr")
    token1 = _login(client, "zhangsan", "secret6").json()["data"]["token"]
    token2 = _login(client, "zhangsan", "secret6").json()["data"]["token"]
    assert token1 != token2
    me1 = client.get("/auth/me", headers={"X-Auth-Token": token1})
    assert me1.status_code == 401  # 重新登录后旧 token 失效
    me2 = client.get("/auth/me", headers={"X-Auth-Token": token2})
    assert me2.status_code == 200


def test_change_password_and_relogin(client, make_user):
    make_user(username="zhangsan", password="secret6", role="hr")
    token = _login(client, "zhangsan", "secret6").json()["data"]["token"]

    # 旧密码错误拒绝
    bad = client.patch(
        "/auth/password",
        json={"old_password": "nope", "new_password": "newpass1"},
        headers={"X-Auth-Token": token},
    )
    assert bad.status_code == 400

    ok = client.patch(
        "/auth/password",
        json={"old_password": "secret6", "new_password": "newpass1"},
        headers={"X-Auth-Token": token},
    )
    assert ok.status_code == 200
    # 改密后旧 token 失效，新密码可登录、旧密码失效
    assert client.get("/auth/me", headers={"X-Auth-Token": token}).status_code == 401
    assert _login(client, "zhangsan", "secret6").status_code == 401
    assert _login(client, "zhangsan", "newpass1").status_code == 200


def test_new_password_min_length(client, make_user):
    make_user(username="zhangsan", password="secret6", role="hr")
    token = _login(client, "zhangsan", "secret6").json()["data"]["token"]
    resp = client.patch(
        "/auth/password",
        json={"old_password": "secret6", "new_password": "123"},
        headers={"X-Auth-Token": token},
    )
    assert resp.status_code == 422


# ---------- 未登录访问 ----------

def test_api_requires_token(unauth_client):
    assert unauth_client.get("/candidates").status_code == 401
    assert unauth_client.get("/jobs").status_code == 401
    assert unauth_client.get("/qa/sessions").status_code == 401
    assert unauth_client.get("/tasks/whatever").status_code == 401
    assert unauth_client.post("/candidates", json={}).status_code == 401


def test_invalid_token_rejected(unauth_client, make_user):
    make_user(username="zhangsan", password="secret6", role="hr")
    resp = unauth_client.get("/candidates", headers={"X-Auth-Token": "not-a-valid-token"})
    assert resp.status_code == 401


# ---------- 面试官数据范围 ----------

def _seed_two_departments(db):
    """技术部（含 1 个职位 1 名候选人）与市场部（含 1 个职位 1 名候选人）。"""
    tech = Department(name="技术部")
    mkt = Department(name="市场部")
    db.add_all([tech, mkt])
    db.commit()
    tech_job = Job(name="算法工程师", department_id=tech.id, status="open")
    mkt_job = Job(name="市场专员", department_id=mkt.id, status="open")
    db.add_all([tech_job, mkt_job])
    db.commit()
    c1 = Candidate(name="张技术", status="review")
    c2 = Candidate(name="李市场", status="review")
    db.add_all([c1, c2])
    db.commit()
    db.add_all(
        [
            ResumeInfo(candidate_id=c1.id, job_id=tech_job.id),
            ResumeInfo(candidate_id=c2.id, job_id=mkt_job.id),
        ]
    )
    db.commit()
    return tech.id, mkt.id, c1.id, c2.id


def _login_interviewer(client, make_user, department_id):
    make_user(username="interviewer_a", password="pw123456", name="面试官A", role="interviewer", department_id=department_id)
    resp = _login(client, "interviewer_a", "pw123456")
    assert resp.status_code == 200
    return resp.json()["data"]["token"]


def test_interviewer_candidates_scoped_to_department(client, make_user, db):
    tech_id, mkt_id, c1_id, c2_id = _seed_two_departments(db)
    token = _login_interviewer(client, make_user, tech_id)

    listing = client.get("/candidates", headers={"X-Auth-Token": token}).json()["data"]
    names = {item["name"] for item in listing["items"]}
    assert names == {"张技术"}

    # 本部门可见，跨部门 404
    ok = client.get(f"/candidates/{c1_id}", headers={"X-Auth-Token": token})
    assert ok.status_code == 200
    cross = client.get(f"/candidates/{c2_id}", headers={"X-Auth-Token": token})
    assert cross.status_code == 404

    # 匹配建议/匹配分同理：跨部门 404
    assert client.get(f"/jobfits/candidates/{c2_id}", headers={"X-Auth-Token": token}).status_code == 404
    assert client.get(f"/matches/candidates/{c2_id}", headers={"X-Auth-Token": token}).status_code == 404


def test_interviewer_write_operations_forbidden(client, make_user, db):
    tech_id, _, c1_id, _ = _seed_two_departments(db)
    token = _login_interviewer(client, make_user, tech_id)
    headers = {"X-Auth-Token": token}

    assert client.post("/candidates", json={"name": "X"}, headers=headers).status_code == 403
    assert client.put(f"/candidates/{c1_id}", json={"name": "Y"}, headers=headers).status_code == 403
    assert client.delete(f"/candidates/{c1_id}", headers=headers).status_code == 403
    assert client.post("/jobs", json={"name": "新职位"}, headers=headers).status_code == 403
    assert client.post("/resumes/upload", headers=headers).status_code == 403
    assert client.post("/matches", json={"job_id": 1, "candidate_id": c1_id, "score": 1}, headers=headers).status_code == 403


def test_hr_sees_all_candidates(client, db):
    _, _, c1_id, c2_id = _seed_two_departments(db)
    listing = client.get("/candidates").json()["data"]
    assert {item["name"] for item in listing["items"]} == {"张技术", "李市场"}
    assert client.get(f"/candidates/{c2_id}").status_code == 200


# ---------- 会话按用户隔离（I-2）与简历文件鉴权（I-1） ----------

def _record(db, sid, user_id, title="会话"):
    """直接通过 service 层落一条会话（绕过 LLM）。"""
    from app.services.qa_session_service import record_exchange

    record_exchange(db, sid, f"{title}的首问", {"category": "general", "answer": {"answer": "ok"}}, user_id=user_id)


def test_qa_sessions_isolated_by_user(client, make_user, db):
    tech_id, _, _, _ = _seed_two_departments(db)
    # HR 是 conftest 首个创建的用户，users.id=1
    _record(db, "sess-hr", 1)
    itoken = _login_interviewer(client, make_user, tech_id)
    iid = db.query(User).filter_by(username="interviewer_a").first().id
    _record(db, "sess-it", iid)  # 面试官的会话

    # 面试官只看到自己的会话；HR 会话的详情/重命名/删除均视为不存在
    items = client.get("/qa/sessions", headers={"X-Auth-Token": itoken}).json()["data"]
    assert [i["session_id"] for i in items] == ["sess-it"]
    assert client.get("/qa/sessions/sess-hr", headers={"X-Auth-Token": itoken}).json()["code"] == 404
    assert client.patch("/qa/sessions/sess-hr", json={"title": "改名"}, headers={"X-Auth-Token": itoken}).json()["code"] == 404
    assert client.delete("/qa/sessions/sess-hr", headers={"X-Auth-Token": itoken}).json()["code"] == 404

    # HR 看到自己的会话，看不到面试官的
    hr_items = client.get("/qa/sessions").json()["data"]
    assert [i["session_id"] for i in hr_items] == ["sess-hr"]
    assert client.get("/qa/sessions/sess-it").json()["code"] == 404


def test_resume_file_access_control(client, make_user, db):
    tech_id, mkt_id, c1_id, c2_id = _seed_two_departments(db)
    itoken = _login_interviewer(client, make_user, tech_id)

    # 本部门候选人但未上传文件 → 404（文件缺失，而非权限拒绝，不暴露路径信息）
    resp = client.get(f"/resumes/{c1_id}/file", headers={"X-Auth-Token": itoken})
    assert resp.status_code == 404
    # 跨部门候选人 → 一律 404（不暴露存在性）
    resp = client.get(f"/resumes/{c2_id}/file", headers={"X-Auth-Token": itoken})
    assert resp.status_code == 404
    # HR 无文件同样 404
    assert client.get(f"/resumes/{c1_id}/file").status_code == 404


# ---------- 确认采纳事件 ----------

def test_candidate_adopt_action_flow(client, db):
    """action 仅为日志字段：reject 不改状态；adopt 置 finish；非法 action 422。"""
    _, _, c1_id, _ = _seed_two_departments(db)

    # reject：不改动任何业务字段，候选人保持 review
    resp = client.put(f"/candidates/{c1_id}", json={"action": "reject", "has_review_note": True})
    assert resp.status_code == 200
    assert resp.json()["data"]["status"] == "review"

    # adopt：状态置 finish，业务更新照常生效
    resp = client.put(
        f"/candidates/{c1_id}",
        json={"status": "finish", "action": "adopt", "has_review_note": False, "fit_changes": []},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["status"] == "finish"

    # 非法 action 值被 schema 拒绝
    resp = client.put(f"/candidates/{c1_id}", json={"action": "hack"})
    assert resp.status_code == 422

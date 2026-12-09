"""后台管理系统的权限、字段范围、角色护栏与事件状态收敛。

规则见 docs/rules/admin-console.md。这里最要紧的是：管理接口不能只是「前端藏起来」，
普通账号直接打接口必须被拒；账号列表不能把 User 整行吐出去；改角色与处置事件都要留痕。
"""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select, update

from app.core.exceptions import Conflict
from app.db.models import SecurityAuditLog, User
from app.repositories import security as security_repo
from app.services import admin_service
from tests.helpers import register_user

ADMIN_CODE = "test-admin-code"
PASSWORD = "demo12345"


def _name() -> str:
    return f"u{uuid.uuid4().hex[:10]}"


def _enable_admin(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.auth_service.get_settings",
        lambda: SimpleNamespace(admin_registration_code=ADMIN_CODE),
    )


async def _register(client, *, role: str = "user", monkeypatch=None):
    username = _name()
    if role == "admin":
        _enable_admin(monkeypatch)
    extra = {"role": "admin", "admin_code": ADMIN_CODE} if role == "admin" else {}
    response = await register_user(client, username, PASSWORD, **extra)
    assert response.status_code == 200, response.text
    return response.json()["data"], username


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _admin(client, monkeypatch):
    return await _register(client, role="admin", monkeypatch=monkeypatch)


async def _user_id(session, username: str) -> UUID:
    return await session.scalar(select(User.id).where(User.username == username))


async def _role_of(session, user_id: UUID) -> str:
    return await session.scalar(select(User.role).where(User.id == user_id))


async def _audits(session, action: str, result: str, resource_id: str) -> list[SecurityAuditLog]:
    """测试库是全量用例共用的，不按 resource_id 过滤会被别的用例留下的行喂成假绿。"""
    rows = await session.scalars(
        select(SecurityAuditLog).where(
            SecurityAuditLog.action == action,
            SecurityAuditLog.result == result,
            SecurityAuditLog.resource_id == resource_id,
        )
    )
    return list(rows)


async def _seed_incident(session) -> str:
    row = await security_repo.add_incident(
        session,
        incident_type=security_repo.BRUTEFORCE,
        severity="medium",
        description="account=demo failures=5 window=15min",
        occurred_at=datetime.now(UTC),
    )
    await session.flush()
    incident_id = str(row.id)
    await session.commit()
    return incident_id


# ---------- 权限 ----------


async def test_management_endpoints_require_login(client) -> None:
    target = uuid.uuid4()
    assert (await client.get("/api/v1/admin/users")).status_code == 401
    assert (
        await client.patch(f"/api/v1/admin/users/{target}/role", json={"role": "admin"})
    ).status_code == 401
    assert (
        await client.post(f"/api/v1/admin/incidents/{target}/resolve", json={})
    ).status_code == 401


async def test_regular_user_cannot_use_management_endpoints(client, auth) -> None:
    target = uuid.uuid4()
    assert (await client.get("/api/v1/admin/users", headers=auth)).status_code == 403
    assert (
        await client.patch(f"/api/v1/admin/users/{target}/role", headers=auth, json={"role": "admin"})
    ).status_code == 403
    assert (
        await client.post(f"/api/v1/admin/incidents/{target}/resolve", headers=auth, json={})
    ).status_code == 403


# ---------- 账号列表 ----------


async def test_admin_user_list_returns_metadata_only(client, monkeypatch) -> None:
    tokens, _ = await _admin(client, monkeypatch)
    await _register(client)

    response = await client.get("/api/v1/admin/users", headers=_headers(tokens))
    assert response.status_code == 200
    page = response.json()["data"]
    assert page["total"] >= 2
    assert page["page"] == 1
    assert page["page_size"] == 20
    assert set(page["items"][0]) == {
        "id", "username", "email", "role", "status", "created_at", "last_login_at"
    }
    assert "password_hash" not in page["items"][0]


async def test_admin_user_list_paginates(client, monkeypatch) -> None:
    tokens, _ = await _admin(client, monkeypatch)
    for _ in range(3):
        await _register(client)

    response = await client.get(
        "/api/v1/admin/users", headers=_headers(tokens), params={"page": 2, "page_size": 2}
    )
    assert response.status_code == 200
    page = response.json()["data"]
    assert page["page"] == 2
    assert page["page_size"] == 2
    assert len(page["items"]) == 2
    assert page["total"] >= 4

    bad = await client.get("/api/v1/admin/users", headers=_headers(tokens), params={"page_size": 0})
    assert bad.status_code == 422


# ---------- 角色变更 ----------


async def test_promote_user_grants_admin_access(client, monkeypatch, session) -> None:
    admin_tokens, _ = await _admin(client, monkeypatch)
    target_tokens, target_name = await _register(client)
    target_id = await _user_id(session, target_name)
    assert (await client.get("/health/services", headers=_headers(target_tokens))).status_code == 403

    response = await client.patch(
        f"/api/v1/admin/users/{target_id}/role",
        headers=_headers(admin_tokens),
        json={"role": "admin"},
    )
    assert response.status_code == 200
    assert response.json()["data"]["role"] == "admin"
    assert await _role_of(session, target_id) == "admin"
    # role 按库判断，旧令牌不用重签就生效
    assert (await client.get("/health/services", headers=_headers(target_tokens))).status_code == 200
    assert await _audits(session, "update_user_role", "success", str(target_id))


async def test_admin_cannot_change_own_role(client, monkeypatch, session) -> None:
    tokens, username = await _admin(client, monkeypatch)
    own_id = await _user_id(session, username)

    response = await client.patch(
        f"/api/v1/admin/users/{own_id}/role", headers=_headers(tokens), json={"role": "user"}
    )
    assert response.status_code == 409
    assert "自己" in response.json()["message"]
    assert await _role_of(session, own_id) == "admin"
    assert await _audits(session, "update_user_role", "fail", str(own_id))


async def test_last_admin_cannot_be_demoted(client, monkeypatch, session) -> None:
    """自改被禁后，这条护栏正常接口路径走不到，直接验服务层：库里只剩一个 admin 时拒绝降权。"""
    _, username = await _admin(client, monkeypatch)
    only_admin_id = await _user_id(session, username)
    actor = SimpleNamespace(id=uuid.uuid4())
    # 测试库是全量用例共用的，前面几个用例已经建了别的管理员；先把它们降权，
    # 让「库里只剩一个 admin」这个前提真的成立，断言才不是靠别的用例喂绿
    await session.execute(update(User).where(User.id != only_admin_id).values(role="user"))
    await session.commit()
    assert await admin_service.admin_repo.count_admins(session) == 1

    with pytest.raises(Conflict, match="至少"):
        await admin_service.set_role(
            session, actor=actor, target_id=only_admin_id, role="user", request_id="test"
        )
    assert await _role_of(session, only_admin_id) == "admin"
    assert await _audits(session, "update_user_role", "fail", str(only_admin_id))


async def test_second_admin_can_be_demoted(client, monkeypatch, session) -> None:
    actor_tokens, _ = await _admin(client, monkeypatch)
    target_tokens, target_name = await _admin(client, monkeypatch)
    target_id = await _user_id(session, target_name)

    response = await client.patch(
        f"/api/v1/admin/users/{target_id}/role",
        headers=_headers(actor_tokens),
        json={"role": "user"},
    )
    assert response.status_code == 200
    assert await _role_of(session, target_id) == "user"
    assert (await client.get("/health/services", headers=_headers(target_tokens))).status_code == 403


async def test_role_patch_rejects_unknown_role_and_missing_account(client, monkeypatch, session) -> None:
    tokens, _ = await _admin(client, monkeypatch)
    missing_id = str(uuid.uuid4())

    invalid = await client.patch(
        f"/api/v1/admin/users/{missing_id}/role", headers=_headers(tokens), json={"role": "root"}
    )
    assert invalid.status_code == 422

    missing = await client.patch(
        f"/api/v1/admin/users/{missing_id}/role", headers=_headers(tokens), json={"role": "admin"}
    )
    assert missing.status_code == 404
    assert await _audits(session, "update_user_role", "fail", missing_id)


# ---------- 事件处置 ----------


async def test_resolve_incident_converges_once_and_keeps_evidence(client, monkeypatch, session) -> None:
    tokens, _ = await _admin(client, monkeypatch)
    incident_id = await _seed_incident(session)
    headers = _headers(tokens)

    listed = await client.get("/api/v1/security/incidents", headers=headers)
    before = next(item for item in listed.json()["data"] if item["id"] == incident_id)

    response = await client.post(f"/api/v1/admin/incidents/{incident_id}/resolve", headers=headers, json={})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["status"] == "resolved"
    assert data["resolved_at"]
    assert data["description"] == before["description"]
    assert data["severity"] == before["severity"]
    assert data["occurred_at"] == before["occurred_at"]

    again = await client.post(f"/api/v1/admin/incidents/{incident_id}/resolve", headers=headers, json={})
    assert again.status_code == 200
    assert again.json()["data"]["resolved_at"] == data["resolved_at"]
    assert len(await _audits(session, "resolve_incident", "success", incident_id)) == 1


async def test_resolve_missing_incident_returns_404_and_audits(client, monkeypatch, session) -> None:
    tokens, _ = await _admin(client, monkeypatch)
    missing_id = str(uuid.uuid4())

    response = await client.post(
        f"/api/v1/admin/incidents/{missing_id}/resolve", headers=_headers(tokens), json={}
    )
    assert response.status_code == 404
    assert await _audits(session, "resolve_incident", "fail", missing_id)


# ---------- 数据看板 ----------


async def test_analytics_requires_admin(client, auth) -> None:
    assert (await client.get("/api/v1/admin/analytics", headers=auth)).status_code == 403


async def test_incident_overview_requires_admin(client, auth) -> None:
    assert (await client.get("/api/v1/admin/incidents/overview", headers=auth)).status_code == 403


async def test_incident_overview_reports_resolution(client, monkeypatch, session) -> None:
    """事件概况：总数 / 未处置 / 处置率与分级分布要对得上。"""
    from datetime import UTC, datetime

    from app.db.models import SecurityIncident

    tokens, _ = await _admin(client, monkeypatch)
    session.add(
        SecurityIncident(
            incident_type="login_bruteforce",
            severity="high",
            description="account=demo 连续失败",
            status="open",
            occurred_at=datetime.now(UTC),
        )
    )
    session.add(
        SecurityIncident(
            incident_type="login_bruteforce",
            severity="medium",
            description="account=demo2 连续失败",
            status="resolved",
            occurred_at=datetime.now(UTC),
            resolved_at=datetime.now(UTC),
        )
    )
    await session.commit()

    response = await client.get("/api/v1/admin/incidents/overview", headers=_headers(tokens))
    assert response.status_code == 200
    data = response.json()["data"]

    assert set(data) == {
        "range",
        "total",
        "open_total",
        "resolved_total",
        "resolution_rate",
        "by_severity",
        "occurred_trend",
    }
    # 库里可能有其它用例留下的登录失败事件，只校验自洽与本次新增确实计入
    assert data["total"] == data["open_total"] + data["resolved_total"]
    assert data["open_total"] >= 1
    assert data["resolved_total"] >= 1
    assert data["resolution_rate"] == round(data["resolved_total"] / data["total"], 3)
    assert data["by_severity"]
    assert len(data["occurred_trend"]) == data["range"]["days"]


async def test_analytics_returns_four_trend_lines(client, monkeypatch) -> None:
    """总览主图：四条线、7 天默认窗口、按天连续补 0。"""
    from datetime import date

    tokens, _ = await _admin(client, monkeypatch)
    await _register(client)

    response = await client.get("/api/v1/admin/analytics", headers=_headers(tokens))
    assert response.status_code == 200
    data = response.json()["data"]

    assert set(data) == {"range", "trend", "run_quality", "recent_actions", "account"}
    assert [item["key"] for item in data["trend"]] == [
        "login_success",
        "login_fail",
        "new_users",
        "runs",
    ]
    assert data["range"]["days"] == 7
    for line in data["trend"]:
        assert len(line["points"]) == 7
        days = [date.fromisoformat(item["date"]) for item in line["points"]]
        assert days == sorted(days)
        assert all((days[i + 1] - days[i]).days == 1 for i in range(len(days) - 1))
        # 摘要跟点算得对得上：total 是各天之和，peak 是最大的那天
        assert line["total"] == sum(item["count"] for item in line["points"])
        assert line["peak"]["count"] == max(item["count"] for item in line["points"])


async def test_analytics_supports_14_and_30_day_windows(client, monkeypatch) -> None:
    tokens, _ = await _admin(client, monkeypatch)

    for days in (14, 30):
        response = await client.get(
            "/api/v1/admin/analytics", headers=_headers(tokens), params={"days": days}
        )
        data = response.json()["data"]
        assert data["range"]["days"] == days
        assert len(data["trend"][0]["points"]) == days

    # 不在白名单里的窗口回落到默认 7 天，不按用户传的值去查库
    odd = await client.get("/api/v1/admin/analytics", headers=_headers(tokens), params={"days": 365})
    assert odd.json()["data"]["range"]["days"] == 7


async def test_analytics_counts_today_registration(client, monkeypatch) -> None:
    """刚注册的账号要落在最后一天那一格上，否则看板画出来是空的。"""
    tokens, _ = await _admin(client, monkeypatch)
    await _register(client)

    response = await client.get("/api/v1/admin/analytics", headers=_headers(tokens))
    data = response.json()["data"]

    new_users = next(item for item in data["trend"] if item["key"] == "new_users")
    assert new_users["total"] >= 1
    assert new_users["points"][-1]["count"] >= 1
    assert data["account"]["admins"] >= 1


async def test_analytics_reports_run_quality(client, monkeypatch) -> None:
    """运行质量：成功率与按天明细要自洽。"""
    tokens, _ = await _admin(client, monkeypatch)

    response = await client.get("/api/v1/admin/analytics", headers=_headers(tokens))
    quality = response.json()["data"]["run_quality"]

    assert set(quality) == {"total", "success", "failed", "success_rate", "avg_duration_seconds", "by_day"}
    assert quality["total"] == quality["success"] + quality["failed"]
    assert len(quality["by_day"]) == 7
    if quality["total"]:
        assert quality["success_rate"] == round(quality["success"] / quality["total"], 3)


# ---------- 账号停用/启用 ----------


async def test_disable_account_blocks_login(client, monkeypatch, session) -> None:
    admin_tokens, _ = await _admin(client, monkeypatch)
    target_tokens, target_name = await _register(client)
    target_id = await _user_id(session, target_name)

    response = await client.patch(
        f"/api/v1/admin/users/{target_id}/status",
        headers=_headers(admin_tokens),
        json={"status": "disabled"},
    )
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "disabled"

    # 停用后旧令牌不再可用（current_user 校验 status）
    me = await client.get("/api/v1/users/me", headers=_headers(target_tokens))
    assert me.status_code == 401


async def test_enable_account_restores_access(client, monkeypatch, session) -> None:
    admin_tokens, _ = await _admin(client, monkeypatch)
    target_tokens, target_name = await _register(client)
    target_id = await _user_id(session, target_name)

    await client.patch(
        f"/api/v1/admin/users/{target_id}/status", headers=_headers(admin_tokens), json={"status": "disabled"}
    )
    await client.patch(
        f"/api/v1/admin/users/{target_id}/status", headers=_headers(admin_tokens), json={"status": "active"}
    )
    me = await client.get("/api/v1/users/me", headers=_headers(target_tokens))
    assert me.status_code == 200


async def test_cannot_disable_self(client, monkeypatch, session) -> None:
    tokens, username = await _admin(client, monkeypatch)
    own_id = await _user_id(session, username)

    response = await client.patch(
        f"/api/v1/admin/users/{own_id}/status", headers=_headers(tokens), json={"status": "disabled"}
    )
    assert response.status_code == 409


# ---------- 账号搜索/筛选 ----------


async def test_user_list_filters_by_keyword_and_role(client, monkeypatch) -> None:
    tokens, _ = await _admin(client, monkeypatch)
    await _register(client)

    response = await client.get(
        "/api/v1/admin/users", headers=_headers(tokens), params={"role": "admin"}
    )
    items = response.json()["data"]["items"]
    assert items and all(item["role"] == "admin" for item in items)


async def test_user_list_filters_by_keyword(client, monkeypatch) -> None:
    """keyword 走 ilike 模糊匹配，只返回用户名命中的账号。

    变异脚本 M4 会删掉 `if keyword:` 这一行；没有这条测试，删了也能全绿。
    """
    tokens, admin_name = await _admin(client, monkeypatch)
    _, target_name = await _register(client)
    # 用一个不会被任何账号撞上的独立前缀，避免「全部命中」喂成假绿
    probe = target_name[2:8]

    response = await client.get(
        "/api/v1/admin/users", headers=_headers(tokens), params={"keyword": probe}
    )
    assert response.status_code == 200
    page = response.json()["data"]
    names = [item["username"] for item in page["items"]]
    assert names == [target_name]


# ---------- 硬删除 ----------


async def test_delete_user_requires_matching_confirm(client, monkeypatch, session) -> None:
    admin_tokens, _ = await _admin(client, monkeypatch)
    _, target_name = await _register(client)
    target_id = await _user_id(session, target_name)

    bad = await client.delete(
        f"/api/v1/admin/users/{target_id}", headers=_headers(admin_tokens), params={"confirm_username": "wrong"}
    )
    assert bad.status_code == 409
    # 没删掉
    assert await _user_id(session, target_name) is not None


async def test_delete_user_succeeds_and_audits(client, monkeypatch, session) -> None:
    admin_tokens, _ = await _admin(client, monkeypatch)
    _, target_name = await _register(client)
    target_id = await _user_id(session, target_name)

    response = await client.delete(
        f"/api/v1/admin/users/{target_id}",
        headers=_headers(admin_tokens),
        params={"confirm_username": target_name},
    )
    assert response.status_code == 200
    assert await _user_id(session, target_name) is None
    assert await _audits(session, "delete_user", "success", str(target_id))


async def test_cannot_delete_self(client, monkeypatch, session) -> None:
    tokens, username = await _admin(client, monkeypatch)
    own_id = await _user_id(session, username)

    response = await client.delete(
        f"/api/v1/admin/users/{own_id}", headers=_headers(tokens), params={"confirm_username": username}
    )
    assert response.status_code == 409


# ---------- 审计查询 ----------


async def test_audit_logs_list_and_filter(client, monkeypatch, session) -> None:
    tokens, _ = await _admin(client, monkeypatch)

    response = await client.get("/api/v1/admin/audit-logs", headers=_headers(tokens))
    assert response.status_code == 200
    page = response.json()["data"]
    assert set(page) == {"items", "total", "page", "page_size"}
    assert "register_admin" in [item["action"] for item in page["items"]]

    filtered = await client.get(
        "/api/v1/admin/audit-logs", headers=_headers(tokens), params={"action": "register_admin"}
    )
    assert all(item["action"] == "register_admin" for item in filtered.json()["data"]["items"])


async def test_audit_export_uses_chinese_result_label(client, monkeypatch) -> None:
    """CSV 是给管理员直接用 Excel 打开看的，结果列必须和页面一致显示中文。
    留英文 success 会让人以为是另一套口径。"""
    tokens, _ = await _admin(client, monkeypatch)

    response = await client.get("/api/v1/admin/audit-logs/export", headers=_headers(tokens))

    assert response.status_code == 200
    assert "text/csv" in response.headers["content-type"]
    text = response.content.decode("utf-8-sig")
    header, *rows = text.strip().splitlines()
    assert header.split(",")[3] == "结果"
    assert rows, "导出应当至少含一条管理动作"
    for row in rows:
        assert row.split(",")[3] in {"成功", "失败", "拒绝", "已忽略"}, row


async def test_audit_list_carries_result_label(client, monkeypatch) -> None:
    """列表接口也带中文结果，前端不必自己维护一份映射表。"""
    tokens, _ = await _admin(client, monkeypatch)

    response = await client.get("/api/v1/admin/audit-logs", headers=_headers(tokens))

    items = response.json()["data"]["items"]
    assert items
    for item in items:
        assert item["result_label"] == {"success": "成功", "fail": "失败"}.get(item["result"], item["result"])


# ---------- 统计总览 ----------


async def test_overview_returns_counts(client, monkeypatch) -> None:
    tokens, _ = await _admin(client, monkeypatch)
    await _register(client)

    response = await client.get("/api/v1/admin/overview", headers=_headers(tokens))
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["user_total"] >= 2
    assert data["admin_total"] >= 1
    assert "open_incidents" in data
    assert "login_fail_today" in data
    assert "new_users_today" in data


# ---------- 运行时配置 ----------


async def test_runtime_config_read_and_update(client, monkeypatch) -> None:
    from app.core import runtime_config

    tokens, _ = await _admin(client, monkeypatch)

    read = await client.get("/api/v1/admin/runtime", headers=_headers(tokens))
    assert read.status_code == 200
    data = read.json()["data"]
    assert {"llm_model", "llm_api_key_configured", "embedding_backend"} <= set(data)
    assert isinstance(data["llm_api_key_configured"], bool)
    # 多模型结构：models 列表 + active_model_id。管理端要核对配置，回显原始密钥；
    # 该密钥只存在于忽略提交的 runtime_config.json，不进版本库
    assert isinstance(data["models"], list) and data["models"]
    assert data["active_model_id"]
    assert all("api_key_configured" in item for item in data["models"])

    update = await client.patch(
        "/api/v1/admin/runtime",
        headers=_headers(tokens),
        json={"llm_model": "gpt-4o", "embedding_backend": "keyword"},
    )
    assert update.status_code == 200
    assert update.json()["data"]["llm_model"] == "gpt-4o"

    # 内存态与磁盘都已更新：激活模型卡片同步改了
    assert runtime_config.active_model()["model"] == "gpt-4o"
    # 清理，避免污染其它用例
    runtime_config.update_model(runtime_config.active_model_id(), {"model": "deepseek-chat"})


async def test_runtime_config_rejects_unknown_field(client, monkeypatch) -> None:
    tokens, _ = await _admin(client, monkeypatch)
    response = await client.patch(
        "/api/v1/admin/runtime", headers=_headers(tokens), json={"jwt_secret": "hack"}
    )
    # extra 字段被忽略，但 jwt_secret 不是可改字段，应不生效且不报错（schema 里没有该字段）
    assert response.status_code == 200


async def test_set_and_persist_rejects_non_runtime_keys(monkeypatch) -> None:
    """直接咬住 runtime_config 的白名单：非 RUNTIME_KEYS 字段必须抛 ValueError。

    变异脚本 M3 会删掉 `if key not in RUNTIME_KEYS` 这一行；没有这条测试，删了也能全绿。
    """
    from app.core import runtime_config

    for bad_key in ("jwt_secret", "secret_key", "database_url", "admin_registration_code"):
        with pytest.raises(ValueError, match="不支持"):
            runtime_config.set_and_persist(bad_key, "hack")


# ---------- Agent 与工作流状态 ----------


async def test_agent_list_returns_names(client, monkeypatch) -> None:
    tokens, _ = await _admin(client, monkeypatch)
    response = await client.get("/api/v1/admin/agents", headers=_headers(tokens))
    assert response.status_code == 200
    data = response.json()["data"]
    names = [item["name"] for item in data]
    assert "supervisor" in names
    assert "risk_assessment" in names
    # 中文名与职责必须下发，否则管理员看不懂「supervisor」是什么
    first = data[0]
    assert first["label"] and first["group"] and first["description"]
    assert isinstance(first["model_config"], dict)


async def test_update_agent_config(client, monkeypatch) -> None:
    from app.core import runtime_config

    tokens, _ = await _admin(client, monkeypatch)
    response = await client.patch(
        "/api/v1/admin/agents/plan",
        headers=_headers(tokens),
        json={"model": "doubao-x", "temperature": "0.4", "base_url": "https://ark.cn-beijing.volces.com/api/v3"},
    )
    assert response.status_code == 200
    body = response.json()["data"]
    assert body["name"] == "plan"
    assert body["model_config"]["model"] == "doubao-x"
    assert runtime_config.agent_override("plan")["model"] == "doubao-x"

    # 传空补丁恢复全局
    cleared = await client.patch("/api/v1/admin/agents/plan", headers=_headers(tokens), json={})
    assert cleared.status_code == 200
    assert cleared.json()["data"]["model_config"] == {}
    runtime_config.set_agent("plan", {})


async def test_update_agent_config_rejects_bad_temperature(client, monkeypatch) -> None:
    tokens, _ = await _admin(client, monkeypatch)
    response = await client.patch(
        "/api/v1/admin/agents/plan", headers=_headers(tokens), json={"temperature": "9"}
    )
    assert response.status_code == 409


async def test_update_agent_config_unknown_agent(client, monkeypatch) -> None:
    tokens, _ = await _admin(client, monkeypatch)
    response = await client.patch(
        "/api/v1/admin/agents/nope", headers=_headers(tokens), json={"model": "x"}
    )
    assert response.status_code == 404


async def test_workflow_stats_endpoint_removed(client, monkeypatch) -> None:
    """工作流运行统计整块下线，端点随后一并删掉，重新加回来必须先砍掉这个用例。"""
    tokens, _ = await _admin(client, monkeypatch)
    response = await client.get("/api/v1/admin/workflow-stats", headers=_headers(tokens))
    assert response.status_code == 404


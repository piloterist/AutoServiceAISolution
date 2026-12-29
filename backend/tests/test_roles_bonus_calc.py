"""Роль «Директор» (копия «Управляющего») и право «Расчет бонусов» (Финансы)."""

from sqlalchemy.orm import Session

from app.models.role_tab_visibility import RoleTabVisibility
from app.services.role_permissions import FLAG_BONUS_CALC, role_has_flag


def test_director_is_a_valid_role_and_bonus_calc_roundtrips(client, auth_headers) -> None:
    created = client.post(
        "/api/v1/settings/role-tab-visibility",
        headers=auth_headers,
        json={"role": "Директор", "visible_tabs": ["/budget"], "bonus_calc": True},
    )
    assert created.status_code == 201, created.text
    assert created.json()["bonus_calc"] is True
    row_id = created.json()["id"]

    updated = client.put(
        f"/api/v1/settings/role-tab-visibility/{row_id}",
        headers=auth_headers,
        json={"role": "Директор", "visible_tabs": ["/budget"], "bonus_calc": False},
    )
    assert updated.json()["bonus_calc"] is False


def test_bonus_calc_default_only_for_admin_manager_director(db_session: Session) -> None:
    # роль без строки в таблице: право по умолчанию у Админа, Управляющего и Директора (копия)
    assert role_has_flag(db_session, "Админ", FLAG_BONUS_CALC)
    assert role_has_flag(db_session, "Управляющий", FLAG_BONUS_CALC)
    assert role_has_flag(db_session, "Директор", FLAG_BONUS_CALC)
    assert not role_has_flag(db_session, "Бухгалтер", FLAG_BONUS_CALC)

    # настроенная строка решает: у Управляющего галка есть, у Директора выключена
    db_session.add_all(
        [
            RoleTabVisibility(role="Управляющий", visible_tabs=["/budget"], bonus_calc=True),
            RoleTabVisibility(role="Директор", visible_tabs=["/budget"], bonus_calc=False),
        ]
    )
    db_session.commit()
    assert role_has_flag(db_session, "Управляющий", FLAG_BONUS_CALC)
    assert not role_has_flag(db_session, "Директор", FLAG_BONUS_CALC)


def test_insurer_role_is_valid_and_bonus_tabs_roundtrip(client, auth_headers) -> None:
    created = client.post(
        "/api/v1/settings/role-tab-visibility",
        headers=auth_headers,
        json={
            "role": "Страховщик",
            "visible_tabs": ["/planner", "/budget"],
            "bonus_calc": True,
            "bonus_calc_insurance": True,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert (
        body["bonus_calc_manager"],
        body["bonus_calc_insurance"],
        body["bonus_calc_receptionist"],
    ) == (
        False,
        True,
        False,
    )


def test_bonus_calc_groups_need_the_flag_and_the_tab_and_open_finance_only_for_them(
    db_session: Session,
) -> None:
    from app.services.role_permissions import bonus_calc_groups, finance_bonus_only

    # роль без строки: Админ, Управляющий, Директор видят все три; остальные - ничего
    assert bonus_calc_groups(db_session, "Админ") == ["manager", "insurance", "receptionist"]
    assert bonus_calc_groups(db_session, "Бухгалтер") == []

    db_session.add_all(
        [
            # лист «Финансы» закрыт, но отмечена закладка «Страховщик»: видна только она
            RoleTabVisibility(
                role="Страховщик",
                visible_tabs=["/planner"],
                bonus_calc=True,
                bonus_calc_insurance=True,
            ),
            # лист «Финансы» открыт: видны все его закладки, в «Расчете бонусов» - отмеченные
            RoleTabVisibility(
                role="Бухгалтер",
                visible_tabs=["/planner", "/budget"],
                bonus_calc=True,
                bonus_calc_manager=True,
                bonus_calc_receptionist=True,
            ),
            # «Расчет бонусов» снят - подгалки не действуют
            RoleTabVisibility(
                role="Сотрудник",
                visible_tabs=["/planner"],
                bonus_calc=False,
                bonus_calc_manager=True,
            ),
        ]
    )
    db_session.commit()
    assert bonus_calc_groups(db_session, "Страховщик") == ["insurance"]
    assert finance_bonus_only(db_session, "Страховщик") is True
    assert bonus_calc_groups(db_session, "Бухгалтер") == ["manager", "receptionist"]
    assert finance_bonus_only(db_session, "Бухгалтер") is False
    assert bonus_calc_groups(db_session, "Сотрудник") == []
    assert finance_bonus_only(db_session, "Сотрудник") is False


def test_login_opens_finance_only_for_bonus_tabs(client, auth_headers, db_session: Session) -> None:
    from app.models.user import User
    from app.services.auth_service import hash_password

    db_session.add(
        RoleTabVisibility(
            role="Страховщик",
            visible_tabs=["/planner"],
            bonus_calc=True,
            bonus_calc_insurance=True,
        )
    )
    db_session.add(
        User(
            full_name="Иван Страховщик",
            login="ins",
            password_hash=hash_password("pw"),
            role="Страховщик",
            theme="light",
        )
    )
    db_session.commit()
    response = client.post(
        "/api/v1/auth/login", headers=auth_headers, json={"login": "ins", "password": "pw"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["allowed_tabs"] == ["/planner", "/budget"] and body["finance_bonus_only"] is True

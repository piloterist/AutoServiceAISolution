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

"""
Модуль журнала действий сотрудников (modules/audit.py).
Фиксирует дату и время, тип действия, объект, ID, результат, пользователя,
а также предыдущие и новые значения при изменении данных.
"""

import json
from typing import Any
from storage.db import db_transaction


def _serialize_values(values: dict[str, Any] | str | None) -> str | None:
    if values is None:
        return None
    if isinstance(values, str):
        return values
    return json.dumps(values, ensure_ascii=False, default=str)


def log_action(
    user_id: int | None,
    action: str,
    entity_type: str,
    entity_id: int | None = None,
    details: str | None = None,
    status: str = "SUCCESS",
    old_values: dict[str, Any] | str | None = None,
    new_values: dict[str, Any] | str | None = None,
    cur=None,
) -> None:
    old_json = _serialize_values(old_values)
    new_json = _serialize_values(new_values)

    sql = """
        INSERT INTO audit_log (user_id, action, entity_type, entity_id, status, old_values, new_values, details)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    """
    params = (user_id, action, entity_type, entity_id, status, old_json, new_json, details)

    if cur is not None:
        cur.execute(sql, params)
    else:
        with db_transaction() as local_cur:
            local_cur.execute(sql, params)


def get_audit_logs(
    limit: int = 100,
    user_id: int | None = None,
    action: str | None = None,
    entity_type: str | None = None,
    status: str | None = None,
    search_query: str | None = None,
) -> list[dict]:
    conditions = []
    params = []

    if user_id is not None:
        conditions.append("a.user_id = %s")
        params.append(user_id)
    if action:
        conditions.append("a.action = %s")
        params.append(action)
    if entity_type:
        conditions.append("a.entity_type = %s")
        params.append(entity_type)
    if status:
        conditions.append("a.status = %s")
        params.append(status)
    if search_query:
        q = f"%{search_query.strip()}%"
        conditions.append("(a.details ILIKE %s OR a.action ILIKE %s OR u.username ILIKE %s OR u.full_name ILIKE %s)")
        params.extend([q, q, q, q])

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    params.append(limit)

    query = f"""
        SELECT a.*, u.username, u.full_name AS user_full_name
        FROM audit_log a
        LEFT JOIN users u ON a.user_id = u.id
        {where_clause}
        ORDER BY a.created_at DESC, a.id DESC
        LIMIT %s
    """

    with db_transaction() as cur:
        cur.execute(query, tuple(params))
        return [dict(row) for row in cur.fetchall()]

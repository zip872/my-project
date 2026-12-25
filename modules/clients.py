"""
Модуль управления базой клиентов гостиницы (modules/clients.py).
Поддерживает регистрацию, редактирование, поиск по ФИО/телефону/email/документу,
фильтрацию и сортировку.
"""

import psycopg2.errors
from storage.db import db_transaction
from modules.audit import log_action


def get_client_by_id(client_id: int) -> dict | None:
    with db_transaction() as cur:
        cur.execute("SELECT * FROM clients WHERE id = %s", (client_id,))
        row = cur.fetchone()
        return dict(row) if row else None


def get_all_clients(
    search_query: str | None = None,
    has_active_bookings: bool | None = None,
    sort_by: str = "full_name",
    sort_dir: str = "asc",
) -> list[dict]:
    conditions = []
    params = []

    if search_query:
        q = f"%{search_query.strip()}%"
        conditions.append(
            "(c.full_name ILIKE %s OR c.phone ILIKE %s OR COALESCE(c.email, '') ILIKE %s OR COALESCE(c.doc_number, '') ILIKE %s)"
        )
        params.extend([q, q, q, q])

    if has_active_bookings is True:
        conditions.append(
            "EXISTS (SELECT 1 FROM bookings b WHERE b.client_id = c.id AND b.status IN ('booked', 'checked_in'))"
        )
    elif has_active_bookings is False:
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM bookings b WHERE b.client_id = c.id AND b.status IN ('booked', 'checked_in'))"
        )

    allowed_sorts = {
        "full_name": "c.full_name",
        "phone": "c.phone",
        "created_at": "c.created_at",
    }
    order_col = allowed_sorts.get(sort_by, "c.full_name")
    order_dir = "DESC" if sort_dir.lower() == "desc" else "ASC"
    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    query = f"""
        SELECT c.*,
               COUNT(b.id) AS total_bookings,
               COUNT(b.id) FILTER (WHERE b.status IN ('booked', 'checked_in')) AS active_bookings
        FROM clients c
        LEFT JOIN bookings b ON b.client_id = c.id
        {where_clause}
        GROUP BY c.id
        ORDER BY {order_col} {order_dir}, c.id ASC
    """

    with db_transaction() as cur:
        cur.execute(query, tuple(params))
        return [dict(row) for row in cur.fetchall()]


def create_client(
    full_name: str,
    phone: str,
    email: str | None = None,
    doc_number: str | None = None,
    actor_id: int | None = None,
) -> dict:
    clean_name = full_name.strip()
    clean_phone = phone.strip()
    clean_email = email.strip() if email and email.strip() else None
    clean_doc = doc_number.strip() if doc_number and doc_number.strip() else None

    if len(clean_name) < 2:
        raise ValueError("ФИО клиента должно содержать минимум 2 символа.")
    if len(clean_phone) < 5:
        raise ValueError("Укажите корректный номер телефона клиента.")

    try:
        with db_transaction() as cur:
            cur.execute(
                """
                INSERT INTO clients (full_name, phone, email, doc_number)
                VALUES (%s, %s, %s, %s)
                RETURNING *
                """,
                (clean_name, clean_phone, clean_email, clean_doc),
            )
            client = dict(cur.fetchone())
            log_action(
                actor_id,
                "CREATE_CLIENT",
                "client",
                client["id"],
                f"Зарегистрирован клиент {clean_name} ({clean_phone})",
                new_values={"full_name": clean_name, "phone": clean_phone, "email": clean_email},
                cur=cur,
            )
            return client
    except psycopg2.errors.UniqueViolation:
        raise ValueError(f"Клиент с телефоном «{clean_phone}» уже зарегистрирован.")


def update_client(
    client_id: int,
    full_name: str,
    phone: str,
    email: str | None = None,
    doc_number: str | None = None,
    actor_id: int | None = None,
) -> dict:
    clean_name = full_name.strip()
    clean_phone = phone.strip()
    clean_email = email.strip() if email and email.strip() else None
    clean_doc = doc_number.strip() if doc_number and doc_number.strip() else None

    if len(clean_name) < 2 or len(clean_phone) < 5:
        raise ValueError("Проверьте корректность ФИО и телефона клиента.")

    try:
        with db_transaction() as cur:
            cur.execute("SELECT * FROM clients WHERE id = %s FOR UPDATE", (client_id,))
            old_client = cur.fetchone()
            if not old_client:
                raise ValueError("Клиент не найден.")

            cur.execute(
                """
                UPDATE clients
                SET full_name = %s, phone = %s, email = %s, doc_number = %s
                WHERE id = %s
                RETURNING *
                """,
                (clean_name, clean_phone, clean_email, clean_doc, client_id),
            )
            updated = dict(cur.fetchone())
            log_action(
                actor_id,
                "UPDATE_CLIENT",
                "client",
                client_id,
                f"Обновлены данные клиента {clean_name}",
                old_values={
                    "full_name": old_client["full_name"],
                    "phone": old_client["phone"],
                    "email": old_client["email"],
                },
                new_values={
                    "full_name": updated["full_name"],
                    "phone": updated["phone"],
                    "email": updated["email"],
                },
                cur=cur,
            )
            return updated
    except psycopg2.errors.UniqueViolation:
        raise ValueError(f"Телефон «{clean_phone}» уже закреплён за другим клиентом.")

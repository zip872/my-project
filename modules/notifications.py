"""
Модуль внутренних уведомлений пользователей (modules/notifications.py).
Автоматически создаёт уведомления при значимых событиях системы,
поддерживает счётчик непрочитанных и отметку прочтения.
"""

from storage.db import db_transaction


def create_notification(
    user_id: int,
    event_type: str,
    title: str,
    message: str,
    cur=None,
) -> dict | None:
    sql = """
        INSERT INTO notifications (user_id, event_type, title, message)
        VALUES (%s, %s, %s, %s)
        RETURNING *
    """
    if cur is not None:
        cur.execute(sql, (user_id, event_type, title, message))
        row = cur.fetchone()
        return dict(row) if row else None

    with db_transaction() as local_cur:
        local_cur.execute(sql, (user_id, event_type, title, message))
        row = local_cur.fetchone()
        return dict(row) if row else None


def notify_roles(
    roles: tuple[str, ...],
    event_type: str,
    title: str,
    message: str,
    exclude_user_id: int | None = None,
    cur=None,
) -> int:
    def _execute(c):
        if exclude_user_id is not None:
            c.execute(
                "SELECT id FROM users WHERE role = ANY(%s) AND is_blocked = FALSE AND id != %s",
                (list(roles), exclude_user_id),
            )
        else:
            c.execute(
                "SELECT id FROM users WHERE role = ANY(%s) AND is_blocked = FALSE",
                (list(roles),),
            )
        users = c.fetchall()
        for u in users:
            create_notification(u["id"], event_type, title, message, cur=c)
        return len(users)

    if cur is not None:
        return _execute(cur)
    with db_transaction() as local_cur:
        return _execute(local_cur)


def get_user_notifications(user_id: int, unread_only: bool = False, limit: int = 50) -> list[dict]:
    with db_transaction() as cur:
        if unread_only:
            cur.execute(
                """
                SELECT * FROM notifications
                WHERE user_id = %s AND is_read = FALSE
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,
                (user_id, limit),
            )
        else:
            cur.execute(
                """
                SELECT * FROM notifications
                WHERE user_id = %s
                ORDER BY is_read ASC, created_at DESC, id DESC
                LIMIT %s
                """,
                (user_id, limit),
            )
        return [dict(row) for row in cur.fetchall()]


def get_unread_count(user_id: int) -> int:
    with db_transaction() as cur:
        cur.execute(
            "SELECT COUNT(*) AS cnt FROM notifications WHERE user_id = %s AND is_read = FALSE",
            (user_id,),
        )
        return int(cur.fetchone()["cnt"])


def mark_notification_read(notification_id: int, user_id: int) -> bool:
    with db_transaction() as cur:
        cur.execute(
            "UPDATE notifications SET is_read = TRUE WHERE id = %s AND user_id = %s RETURNING id",
            (notification_id, user_id),
        )
        return cur.fetchone() is not None


def mark_all_notifications_read(user_id: int) -> int:
    with db_transaction() as cur:
        cur.execute(
            "UPDATE notifications SET is_read = TRUE WHERE user_id = %s AND is_read = FALSE",
            (user_id,),
        )
        return cur.rowcount

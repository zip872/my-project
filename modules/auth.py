"""
Модуль аутентификации, управления учётными записями и разграничения прав доступа (modules/auth.py).
Поддерживает 3 роли ('receptionist', 'manager', 'admin'), защиту последнего активного админа,
редактирование профиля, смену пароля, поиск и статистику пользователей.
"""

from functools import wraps
import psycopg2.errors
from flask import session, redirect, url_for, abort
from werkzeug.security import generate_password_hash, check_password_hash
from storage.db import db_transaction
from modules.audit import log_action

VALID_ROLES = ("receptionist", "manager", "admin")

ROLE_LABELS = {
    "receptionist": "Администратор стойки",
    "manager": "Управляющий",
    "admin": "Системный администратор",
}


def hash_password(plain_password: str) -> str:
    return generate_password_hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    return check_password_hash(password_hash, plain_password)


def login_required(view_func):
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return view_func(*args, **kwargs)
    return wrapped_view


def role_required(*allowed_roles: str):
    def decorator(view_func):
        @wraps(view_func)
        def wrapped_view(*args, **kwargs):
            if "user_id" not in session:
                return redirect(url_for("login"))
            if session.get("role") not in allowed_roles:
                abort(403)
            return view_func(*args, **kwargs)
        return wrapped_view
    return decorator


def mask_client_doc(doc_number: str | None) -> str:
    if not doc_number or len(doc_number) < 4:
        return "****"
    return f"{doc_number[:2]}** ***{doc_number[-2:]}"


def authenticate_user(username: str, plain_password: str) -> dict:
    clean_username = username.strip()
    with db_transaction() as cur:
        cur.execute(
            "SELECT id, username, password_hash, full_name, email, role, is_blocked FROM users WHERE username = %s",
            (clean_username,),
        )
        user = cur.fetchone()
        if not user or not verify_password(plain_password, user["password_hash"]):
            log_action(
                None,
                "LOGIN_FAILED",
                "user",
                user["id"] if user else None,
                f"Неудачная попытка входа: {clean_username}",
                status="ERROR",
                cur=cur,
            )
            raise ValueError("Неверный логин или пароль.")
        if user["is_blocked"]:
            log_action(
                user["id"],
                "LOGIN_BLOCKED",
                "user",
                user["id"],
                f"Попытка входа заблокированного пользователя: {clean_username}",
                status="ERROR",
                cur=cur,
            )
            raise PermissionError("Учётная запись заблокирована администратором.")

        log_action(user["id"], "LOGIN", "user", user["id"], f"Вход в систему ({user['role']})", cur=cur)
        return {
            "id": user["id"],
            "username": user["username"],
            "full_name": user["full_name"],
            "email": user["email"],
            "role": user["role"],
        }


def get_user_by_id(user_id: int) -> dict | None:
    with db_transaction() as cur:
        cur.execute(
            "SELECT id, username, full_name, email, role, is_blocked, created_at FROM users WHERE id = %s",
            (user_id,),
        )
        row = cur.fetchone()
        return dict(row) if row else None


def create_user(
    username: str,
    plain_password: str,
    full_name: str,
    role: str,
    email: str | None = None,
    actor_id: int | None = None,
) -> dict:
    clean_username = username.strip()
    clean_name = full_name.strip()
    clean_email = email.strip() if email and email.strip() else None

    if len(clean_username) < 3:
        raise ValueError("Логин должен содержать минимум 3 символа.")
    if not clean_name:
        raise ValueError("ФИО сотрудника обязательно для заполнения.")
    if role not in VALID_ROLES:
        raise ValueError(f"Недопустимая роль. Доступны: {', '.join(VALID_ROLES)}")
    if len(plain_password) < 4:
        raise ValueError("Пароль должен содержать минимум 4 символа.")

    try:
        with db_transaction() as cur:
            cur.execute(
                """
                INSERT INTO users (username, password_hash, full_name, email, role)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id, username, full_name, email, role, is_blocked, created_at
                """,
                (clean_username, hash_password(plain_password), clean_name, clean_email, role),
            )
            new_user = dict(cur.fetchone())
            log_action(
                actor_id,
                "CREATE_USER",
                "user",
                new_user["id"],
                f"Создан пользователь {clean_username} ({role})",
                new_values={"username": clean_username, "full_name": clean_name, "role": role},
                cur=cur,
            )
            return new_user
    except psycopg2.errors.UniqueViolation:
        raise ValueError(f"Пользователь с логином «{clean_username}» уже существует.")


def update_user_profile(user_id: int, full_name: str, email: str | None = None) -> dict:
    clean_name = full_name.strip()
    clean_email = email.strip() if email and email.strip() else None
    if not clean_name:
        raise ValueError("ФИО не может быть пустым.")

    with db_transaction() as cur:
        cur.execute("SELECT full_name, email FROM users WHERE id = %s", (user_id,))
        old_row = cur.fetchone()
        if not old_row:
            raise ValueError("Пользователь не найден.")

        cur.execute(
            """
            UPDATE users
            SET full_name = %s, email = %s
            WHERE id = %s
            RETURNING id, username, full_name, email, role, is_blocked, created_at
            """,
            (clean_name, clean_email, user_id),
        )
        updated = dict(cur.fetchone())
        log_action(
            user_id,
            "UPDATE_PROFILE",
            "user",
            user_id,
            "Обновлены данные личного профиля",
            old_values={"full_name": old_row["full_name"], "email": old_row["email"]},
            new_values={"full_name": clean_name, "email": clean_email},
            cur=cur,
        )
        return updated


def change_user_password(user_id: int, current_password: str, new_password: str) -> bool:
    if len(new_password) < 4:
        raise ValueError("Новый пароль должен содержать минимум 4 символа.")
    if current_password == new_password:
        raise ValueError("Новый пароль должен отличаться от текущего.")

    with db_transaction() as cur:
        cur.execute("SELECT password_hash FROM users WHERE id = %s", (user_id,))
        row = cur.fetchone()
        if not row:
            raise ValueError("Пользователь не найден.")
        if not verify_password(current_password, row["password_hash"]):
            raise ValueError("Неверно указан текущий пароль.")

        cur.execute(
            "UPDATE users SET password_hash = %s WHERE id = %s",
            (hash_password(new_password), user_id),
        )
        log_action(user_id, "CHANGE_PASSWORD", "user", user_id, "Пароль учётной записи изменён", cur=cur)
        return True


def _count_active_admins(cur) -> int:
    cur.execute("SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND is_blocked = FALSE")
    return int(cur.fetchone()["cnt"])


def set_user_blocked(target_user_id: int, is_blocked: bool, actor_id: int) -> bool:
    if target_user_id == actor_id and is_blocked:
        raise ValueError("Нельзя заблокировать собственную учётную запись.")

    with db_transaction() as cur:
        cur.execute("SELECT id, username, role, is_blocked FROM users WHERE id = %s FOR UPDATE", (target_user_id,))
        target = cur.fetchone()
        if not target:
            return False

        if is_blocked and target["role"] == "admin" and not target["is_blocked"]:
            if _count_active_admins(cur) <= 1:
                raise ValueError("Нельзя заблокировать последнего активного администратора системы.")

        cur.execute("UPDATE users SET is_blocked = %s WHERE id = %s", (is_blocked, target_user_id))
        action = "BLOCK_USER" if is_blocked else "UNBLOCK_USER"
        log_action(
            actor_id,
            action,
            "user",
            target_user_id,
            f"Пользователь: {target['username']}",
            old_values={"is_blocked": target["is_blocked"]},
            new_values={"is_blocked": is_blocked},
            cur=cur,
        )
        return True


def update_user_role(target_user_id: int, new_role: str, actor_id: int) -> bool:
    if new_role not in VALID_ROLES:
        raise ValueError("Недопустимая роль.")

    with db_transaction() as cur:
        cur.execute("SELECT id, username, role, is_blocked FROM users WHERE id = %s FOR UPDATE", (target_user_id,))
        target = cur.fetchone()
        if not target:
            return False

        if target["role"] == "admin" and new_role != "admin" and not target["is_blocked"]:
            if _count_active_admins(cur) <= 1:
                raise ValueError("Нельзя понизить роль последнего активного администратора системы.")

        cur.execute("UPDATE users SET role = %s WHERE id = %s", (new_role, target_user_id))
        log_action(
            actor_id,
            "CHANGE_ROLE",
            "user",
            target_user_id,
            f"{target['username']}: {target['role']} -> {new_role}",
            old_values={"role": target["role"]},
            new_values={"role": new_role},
            cur=cur,
        )
        return True


def get_all_users(search_query: str | None = None, role_filter: str | None = None) -> list[dict]:
    conditions = []
    params = []

    if search_query:
        q = f"%{search_query.strip()}%"
        conditions.append("(u.username ILIKE %s OR u.full_name ILIKE %s OR COALESCE(u.email, '') ILIKE %s)")
        params.extend([q, q, q])
    if role_filter and role_filter in VALID_ROLES:
        conditions.append("u.role = %s")
        params.append(role_filter)

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    with db_transaction() as cur:
        cur.execute(
            f"""
            SELECT u.id, u.username, u.full_name, u.email, u.role, u.is_blocked, u.created_at,
                   COUNT(DISTINCT b.id) AS bookings_count,
                   MAX(a.created_at) AS last_activity
            FROM users u
            LEFT JOIN bookings b ON b.created_by = u.id
            LEFT JOIN audit_log a ON a.user_id = u.id
            {where_clause}
            GROUP BY u.id
            ORDER BY u.id ASC
            """,
            tuple(params),
        )
        return [dict(row) for row in cur.fetchall()]


def get_users_stats() -> dict:
    with db_transaction() as cur:
        cur.execute(
            """
            SELECT
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE is_blocked = FALSE) AS active,
                COUNT(*) FILTER (WHERE is_blocked = TRUE) AS blocked,
                COUNT(*) FILTER (WHERE role = 'admin') AS admins,
                COUNT(*) FILTER (WHERE role = 'manager') AS managers,
                COUNT(*) FILTER (WHERE role = 'receptionist') AS receptionists
            FROM users
            """
        )
        return dict(cur.fetchone())

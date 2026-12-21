"""
Модуль аутентификации, управления учётными записями и разграничения прав доступа сотрудников (modules/auth.py).
Обеспечивает вход по логину/паролю, проверку блокировки, поддержку 3 ролей ('receptionist', 'manager', 'admin')
и маскирование персональных данных клиентов.
"""

from functools import wraps
from flask import session, redirect, url_for, abort
from werkzeug.security import generate_password_hash, check_password_hash
from storage.db import db_transaction
from modules.audit import log_action

VALID_ROLES = ("receptionist", "manager", "admin")


def hash_password(plain_password: str) -> str:
    """Возвращает криптографический хеш пароля для хранения в таблице users."""
    return generate_password_hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Проверяет соответствие введённого пароля хешу в БД."""
    return check_password_hash(password_hash, plain_password)


def login_required(view_func):
    """Декоратор: запрещает доступ неавторизованным пользователям ко всем разделам."""
    @wraps(view_func)
    def wrapped_view(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return view_func(*args, **kwargs)
    return wrapped_view


def role_required(*allowed_roles: str):
    """Декоратор: ограничивает доступ к разделам по роли ('receptionist', 'manager', 'admin')."""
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
    """Маскирует серию и номер документа клиента при отображении в общих списках."""
    if not doc_number or len(doc_number) < 4:
        return "****"
    return f"{doc_number[:2]}** ***{doc_number[-2:]}"


def authenticate_user(username: str, plain_password: str) -> dict:
    """Проверяет логин, пароль и статус блокировки учётной записи."""
    with db_transaction() as cur:
        cur.execute(
            "SELECT id, username, password_hash, full_name, role, is_blocked FROM users WHERE username = %s",
            (username.strip(),),
        )
        user = cur.fetchone()
        if not user or not verify_password(plain_password, user["password_hash"]):
            raise ValueError("Неверный логин или пароль.")
        if user["is_blocked"]:
            raise PermissionError("Учётная запись заблокирована администратором.")

        log_action(user["id"], "LOGIN", "user", user["id"], f"Вход в систему ({user['role']})", cur=cur)
        return {
            "id": user["id"],
            "username": user["username"],
            "full_name": user["full_name"],
            "role": user["role"],
        }


def create_user(username: str, plain_password: str, full_name: str, role: str, actor_id: int | None = None) -> dict:
    """Создаёт нового сотрудника (доступно администратору)."""
    if role not in VALID_ROLES:
        raise ValueError(f"Недопустимая роль. Доступны: {', '.join(VALID_ROLES)}")
    if len(plain_password) < 4:
        raise ValueError("Пароль должен содержать минимум 4 символа.")

    with db_transaction() as cur:
        cur.execute(
            """
            INSERT INTO users (username, password_hash, full_name, role)
            VALUES (%s, %s, %s, %s)
            RETURNING id, username, full_name, role, is_blocked, created_at
            """,
            (username.strip(), hash_password(plain_password), full_name.strip(), role),
        )
        new_user = dict(cur.fetchone())
        log_action(actor_id, "CREATE_USER", "user", new_user["id"], f"Создан пользователь {username} ({role})", cur=cur)
        return new_user


def set_user_blocked(target_user_id: int, is_blocked: bool, actor_id: int) -> bool:
    """Блокирует или разблокирует учётную запись сотрудника."""
    if target_user_id == actor_id and is_blocked:
        raise ValueError("Нельзя заблокировать собственную учётную запись.")

    with db_transaction() as cur:
        cur.execute(
            "UPDATE users SET is_blocked = %s WHERE id = %s RETURNING username",
            (is_blocked, target_user_id),
        )
        row = cur.fetchone()
        if not row:
            return False
        action = "BLOCK_USER" if is_blocked else "UNBLOCK_USER"
        log_action(actor_id, action, "user", target_user_id, f"Пользователь: {row['username']}", cur=cur)
        return True


def update_user_role(target_user_id: int, new_role: str, actor_id: int) -> bool:
    """Изменяет роль сотрудника."""
    if new_role not in VALID_ROLES:
        raise ValueError("Недопустимая роль.")

    with db_transaction() as cur:
        cur.execute(
            "UPDATE users SET role = %s WHERE id = %s RETURNING username",
            (new_role, target_user_id),
        )
        row = cur.fetchone()
        if not row:
            return False
        log_action(actor_id, "CHANGE_ROLE", "user", target_user_id, f"{row['username']} -> {new_role}", cur=cur)
        return True


def get_all_users() -> list[dict]:
    """Возвращает список всех сотрудников для административной панели."""
    with db_transaction() as cur:
        cur.execute(
            "SELECT id, username, full_name, role, is_blocked, created_at FROM users ORDER BY id"
        )
        return list(cur.fetchall())

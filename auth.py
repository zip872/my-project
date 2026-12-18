"""
Модуль аутентификации и разграничения прав доступа сотрудников (modules/auth.py).
Обеспечивает вход по логину/паролю, проверку сессии и защиту персональных данных клиентов.
"""

from functools import wraps
from flask import session, redirect, url_for, abort
from werkzeug.security import generate_password_hash, check_password_hash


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
    """Декоратор: ограничивает доступ к разделам по роли ('receptionist', 'manager')."""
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

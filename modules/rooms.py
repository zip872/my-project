"""
Модуль управления номерным фондом, архивирования и восстановления номеров (modules/rooms.py).
Реализует поиск, фильтрацию, сортировку, редактирование, архивирование с сохранением
даты архивации и проверкой бизнес-ограничений (активные брони) и восстановление из архива.
"""

from decimal import Decimal
import psycopg2.errors
from storage.db import db_transaction
from modules.audit import log_action
from modules.notifications import notify_roles


def get_room_by_id(room_id: int) -> dict | None:
    with db_transaction() as cur:
        cur.execute("SELECT * FROM rooms WHERE id = %s", (room_id,))
        row = cur.fetchone()
        return dict(row) if row else None


def get_all_rooms(
    search_query: str | None = None,
    category: str | None = None,
    min_capacity: int | None = None,
    max_price: Decimal | None = None,
    archive_state: str = "active",
    sort_by: str = "room_number",
    sort_dir: str = "asc",
) -> list[dict]:
    conditions = []
    params = []

    if archive_state == "active":
        conditions.append("r.is_active = TRUE AND r.archived_at IS NULL")
    elif archive_state == "archived":
        conditions.append("(r.is_active = FALSE OR r.archived_at IS NOT NULL)")

    if search_query:
        q = f"%{search_query.strip()}%"
        conditions.append("(r.room_number ILIKE %s OR r.category ILIKE %s)")
        params.extend([q, q])

    if category:
        conditions.append("r.category = %s")
        params.append(category)

    if min_capacity is not None and min_capacity > 0:
        conditions.append("r.capacity >= %s")
        params.append(min_capacity)

    if max_price is not None and max_price >= 0:
        conditions.append("r.price_per_night <= %s")
        params.append(max_price)

    allowed_sorts = {
        "room_number": "r.room_number",
        "category": "r.category",
        "capacity": "r.capacity",
        "price_per_night": "r.price_per_night",
        "archived_at": "r.archived_at",
    }
    order_col = allowed_sorts.get(sort_by, "r.room_number")
    order_dir = "DESC" if sort_dir.lower() == "desc" else "ASC"

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    query = f"""
        SELECT r.*,
               (
                   SELECT COUNT(*) FROM bookings b
                   WHERE b.room_id = r.id AND b.status IN ('booked', 'checked_in')
               ) AS active_bookings_count,
               (
                   SELECT COUNT(*) FROM bookings b WHERE b.room_id = r.id
               ) AS total_bookings_count
        FROM rooms r
        {where_clause}
        ORDER BY {order_col} {order_dir}, r.id ASC
    """

    with db_transaction() as cur:
        cur.execute(query, tuple(params))
        return [dict(row) for row in cur.fetchall()]


def get_room_categories() -> list[str]:
    with db_transaction() as cur:
        cur.execute("SELECT DISTINCT category FROM rooms ORDER BY category ASC")
        return [row["category"] for row in cur.fetchall()]


def create_room(
    room_number: str,
    category: str,
    capacity: int,
    price_per_night: Decimal,
    actor_id: int | None = None,
) -> dict:
    clean_num = room_number.strip()
    clean_cat = category.strip()
    if not clean_num:
        raise ValueError("Номер комнаты обязателен.")
    if not clean_cat:
        raise ValueError("Категория номера обязательна.")
    if capacity <= 0:
        raise ValueError("Вместимость должна быть больше 0.")
    if price_per_night < 0:
        raise ValueError("Стоимость за ночь не может быть отрицательной.")

    try:
        with db_transaction() as cur:
            cur.execute(
                """
                INSERT INTO rooms (room_number, category, capacity, price_per_night, is_active, archived_at)
                VALUES (%s, %s, %s, %s, TRUE, NULL)
                RETURNING *
                """,
                (clean_num, clean_cat, capacity, price_per_night),
            )
            room = dict(cur.fetchone())
            log_action(
                actor_id,
                "CREATE_ROOM",
                "room",
                room["id"],
                f"Добавлен номер {clean_num} ({clean_cat})",
                new_values={
                    "room_number": clean_num,
                    "category": clean_cat,
                    "capacity": capacity,
                    "price_per_night": str(price_per_night),
                },
                cur=cur,
            )
            return room
    except psycopg2.errors.UniqueViolation:
        raise ValueError(f"Номер комнаты «{clean_num}» уже существует в системе.")


def update_room(
    room_id: int,
    room_number: str,
    category: str,
    capacity: int,
    price_per_night: Decimal,
    actor_id: int | None = None,
) -> dict:
    clean_num = room_number.strip()
    clean_cat = category.strip()
    if not clean_num or not clean_cat:
        raise ValueError("Номер и категория обязательны для заполнения.")
    if capacity <= 0:
        raise ValueError("Вместимость должна быть больше 0.")
    if price_per_night < 0:
        raise ValueError("Цена не может быть отрицательной.")

    try:
        with db_transaction() as cur:
            cur.execute("SELECT * FROM rooms WHERE id = %s FOR UPDATE", (room_id,))
            old_room = cur.fetchone()
            if not old_room:
                raise ValueError("Номер не найден.")

            cur.execute(
                """
                SELECT MAX(guests_count) AS max_guests
                FROM bookings
                WHERE room_id = %s AND status IN ('booked', 'checked_in')
                """,
                (room_id,),
            )
            max_guests = cur.fetchone()["max_guests"]
            if max_guests and capacity < max_guests:
                raise ValueError(
                    f"Нельзя уменьшить вместимость до {capacity}: есть активная бронь на {max_guests} гостей."
                )

            cur.execute(
                """
                UPDATE rooms
                SET room_number = %s, category = %s, capacity = %s, price_per_night = %s
                WHERE id = %s
                RETURNING *
                """,
                (clean_num, clean_cat, capacity, price_per_night, room_id),
            )
            updated = dict(cur.fetchone())
            log_action(
                actor_id,
                "UPDATE_ROOM",
                "room",
                room_id,
                f"Изменены параметры номера {clean_num}",
                old_values={
                    "room_number": old_room["room_number"],
                    "category": old_room["category"],
                    "capacity": old_room["capacity"],
                    "price_per_night": str(old_room["price_per_night"]),
                },
                new_values={
                    "room_number": updated["room_number"],
                    "category": updated["category"],
                    "capacity": updated["capacity"],
                    "price_per_night": str(updated["price_per_night"]),
                },
                cur=cur,
            )
            return updated
    except psycopg2.errors.UniqueViolation:
        raise ValueError(f"Номер «{clean_num}» уже занят другой записью.")


def archive_room(room_id: int, actor_id: int | None = None) -> dict:
    with db_transaction() as cur:
        cur.execute("SELECT * FROM rooms WHERE id = %s FOR UPDATE", (room_id,))
        room = cur.fetchone()
        if not room:
            raise ValueError("Номер не найден.")

        if not room["is_active"] or room["archived_at"] is not None:
            log_action(
                actor_id,
                "ARCHIVE_ROOM",
                "room",
                room_id,
                f"Попытка повторной архивации номера {room['room_number']}",
                status="ERROR",
                cur=cur,
            )
            raise ValueError(f"Номер {room['room_number']} уже находится в архиве.")

        cur.execute(
            """
            SELECT COUNT(*) AS cnt FROM bookings
            WHERE room_id = %s AND status IN ('booked', 'checked_in')
            """,
            (room_id,),
        )
        active_cnt = int(cur.fetchone()["cnt"])
        if active_cnt > 0:
            log_action(
                actor_id,
                "ARCHIVE_ROOM",
                "room",
                room_id,
                f"Отказ архивации номера {room['room_number']}: активных броней — {active_cnt}",
                status="ERROR",
                cur=cur,
            )
            raise ValueError(
                f"Невозможно архивировать номер {room['room_number']}: по нему есть активные бронирования ({active_cnt} шт.)."
            )

        cur.execute(
            """
            UPDATE rooms
            SET is_active = FALSE, archived_at = CURRENT_TIMESTAMP
            WHERE id = %s
            RETURNING *
            """,
            (room_id,),
        )
        archived = dict(cur.fetchone())

        log_action(
            actor_id,
            "ARCHIVE_ROOM",
            "room",
            room_id,
            f"Номер {archived['room_number']} переведён в архив",
            old_values={"is_active": True, "archived_at": None},
            new_values={"is_active": False, "archived_at": str(archived["archived_at"])},
            cur=cur,
        )
        notify_roles(
            ("manager", "admin"),
            "ROOM_ARCHIVED",
            f"Номер {archived['room_number']} архивирован",
            f"Номер {archived['room_number']} ({archived['category']}) выведен из рабочего фонда в архив.",
            exclude_user_id=actor_id,
            cur=cur,
        )
        return archived


def restore_room(room_id: int, actor_id: int | None = None) -> dict:
    with db_transaction() as cur:
        cur.execute("SELECT * FROM rooms WHERE id = %s FOR UPDATE", (room_id,))
        room = cur.fetchone()
        if not room:
            raise ValueError("Номер не найден.")

        if room["is_active"] and room["archived_at"] is None:
            raise ValueError(f"Номер {room['room_number']} уже активен и не требует восстановления.")

        cur.execute(
            "SELECT id FROM rooms WHERE room_number = %s AND id != %s AND is_active = TRUE",
            (room["room_number"], room_id),
        )
        if cur.fetchone():
            raise ValueError(f"Конфликт восстановления: активный номер {room['room_number']} уже существует.")

        if room["capacity"] <= 0 or room["price_per_night"] < 0:
            raise ValueError("Некорректные параметры номера: обновите вместимость или цену перед восстановлением.")

        old_archived_at = str(room["archived_at"]) if room["archived_at"] else None

        cur.execute(
            """
            UPDATE rooms
            SET is_active = TRUE, archived_at = NULL
            WHERE id = %s
            RETURNING *
            """,
            (room_id,),
        )
        restored = dict(cur.fetchone())

        log_action(
            actor_id,
            "RESTORE_ROOM",
            "room",
            room_id,
            f"Номер {restored['room_number']} восстановлен из архива",
            old_values={"is_active": False, "archived_at": old_archived_at},
            new_values={"is_active": True, "archived_at": None},
            cur=cur,
        )
        notify_roles(
            ("receptionist", "manager", "admin"),
            "ROOM_RESTORED",
            f"Номер {restored['room_number']} восстановлен",
            f"Номер {restored['room_number']} ({restored['category']}) возвращён из архива и доступен для бронирования.",
            exclude_user_id=actor_id,
            cur=cur,
        )
        return restored


def toggle_room_active(room_id: int, is_active: bool, actor_id: int | None = None) -> bool:
    if is_active:
        restore_room(room_id, actor_id)
    else:
        archive_room(room_id, actor_id)
    return True

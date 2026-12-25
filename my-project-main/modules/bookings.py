"""
Модуль бизнес-логики бронирований и аналитики (modules/bookings.py).
Реализует проверку пересечений, защиту от овербукинга, жизненный цикл статусов,
уведомления, персонализацию данных, мультипоиск/фильтрацию/сортировку и аналитический отчёт.
"""

from datetime import date
from decimal import Decimal
import psycopg2.errors
from storage.db import db_transaction
from modules.audit import log_action
from modules.notifications import notify_roles, create_notification


def intervals_overlap(check_in_a: date, check_out_a: date, check_in_b: date, check_out_b: date) -> bool:
    return (check_in_a < check_out_b) and (check_out_a > check_in_b)


def validate_booking_dates(check_in: date, check_out: date) -> None:
    if check_in < date.today():
        raise ValueError("Бронирование задним числом запрещено (дата заезда меньше текущей).")
    if check_out <= check_in:
        raise ValueError("Дата выезда должна быть строго позже даты заезда.")


def calculate_total_cost(check_in: date, check_out: date, price_per_night: Decimal) -> Decimal:
    if check_out <= check_in:
        raise ValueError("Дата выезда должна быть строго позже даты заезда.")
    nights = (check_out - check_in).days
    return price_per_night * Decimal(nights)


def is_room_available(room_id: int, check_in: date, check_out: date, guests_count: int = 1) -> bool:
    if check_out <= check_in:
        return False

    with db_transaction() as cur:
        cur.execute("SELECT capacity, is_active, archived_at FROM rooms WHERE id = %s", (room_id,))
        room = cur.fetchone()
        if not room or not room["is_active"] or room["archived_at"] is not None or room["capacity"] < guests_count:
            return False

        cur.execute(
            """
            SELECT 1 FROM bookings
            WHERE room_id = %s
              AND status IN ('booked', 'checked_in')
              AND check_in < %s
              AND check_out > %s
            LIMIT 1
            """,
            (room_id, check_out, check_in),
        )
        return cur.fetchone() is None


def search_available_rooms(
    check_in: date,
    check_out: date,
    guests_count: int = 1,
    category: str | None = None,
    max_price: Decimal | None = None,
    sort_by: str = "price_per_night",
    sort_dir: str = "asc",
) -> list[dict]:
    validate_booking_dates(check_in, check_out)
    conditions = [
        "r.is_active = TRUE",
        "r.archived_at IS NULL",
        "r.capacity >= %s",
        """NOT EXISTS (
            SELECT 1 FROM bookings b
            WHERE b.room_id = r.id
              AND b.status IN ('booked', 'checked_in')
              AND b.check_in < %s
              AND b.check_out > %s
        )""",
    ]
    params = [guests_count, check_out, check_in]

    if category:
        conditions.append("r.category = %s")
        params.append(category)
    if max_price is not None and max_price >= 0:
        conditions.append("r.price_per_night <= %s")
        params.append(max_price)

    allowed_sorts = {
        "price_per_night": "r.price_per_night",
        "room_number": "r.room_number",
        "capacity": "r.capacity",
        "category": "r.category",
    }
    order_col = allowed_sorts.get(sort_by, "r.price_per_night")
    order_dir = "DESC" if sort_dir.lower() == "desc" else "ASC"

    with db_transaction() as cur:
        cur.execute(
            f"""
            SELECT r.*
            FROM rooms r
            WHERE {' AND '.join(conditions)}
            ORDER BY {order_col} {order_dir}, r.room_number ASC
            """,
            tuple(params),
        )
        rooms = [dict(row) for row in cur.fetchall()]
        for room in rooms:
            room["estimated_cost"] = calculate_total_cost(check_in, check_out, room["price_per_night"])
        return rooms


def create_booking(
    room_id: int,
    client_id: int,
    check_in: date,
    check_out: date,
    guests_count: int = 1,
    actor_id: int | None = None,
) -> dict:
    validate_booking_dates(check_in, check_out)
    if guests_count <= 0:
        raise ValueError("Количество гостей должно быть больше 0.")

    try:
        with db_transaction() as cur:
            cur.execute("SELECT * FROM rooms WHERE id = %s FOR UPDATE", (room_id,))
            room = cur.fetchone()
            if not room:
                raise ValueError("Указанный номер не существует.")
            if not room["is_active"] or room["archived_at"] is not None:
                raise ValueError("Номер находится в архиве и недоступен для бронирования.")
            if room["capacity"] < guests_count:
                raise ValueError(f"Вместимость номера ({room['capacity']}) меньше количества гостей ({guests_count}).")

            cur.execute("SELECT id, full_name FROM clients WHERE id = %s", (client_id,))
            client = cur.fetchone()
            if not client:
                raise ValueError("Указанный клиент не существует.")

            cur.execute(
                """
                SELECT 1 FROM bookings
                WHERE room_id = %s
                  AND status IN ('booked', 'checked_in')
                  AND check_in < %s
                  AND check_out > %s
                LIMIT 1
                """,
                (room_id, check_out, check_in),
            )
            if cur.fetchone():
                raise ValueError("Номер уже забронирован или занят на выбранные даты.")

            total_cost = calculate_total_cost(check_in, check_out, room["price_per_night"])

            cur.execute(
                """
                INSERT INTO bookings (room_id, client_id, created_by, guests_count, check_in, check_out, total_cost, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'booked')
                RETURNING *
                """,
                (room_id, client_id, actor_id, guests_count, check_in, check_out, total_cost),
            )
            booking = dict(cur.fetchone())

            log_action(
                actor_id,
                "CREATE_BOOKING",
                "booking",
                booking["id"],
                f"Номер {room['room_number']}, клиент {client['full_name']}, {check_in} — {check_out}, сумма: {total_cost}",
                new_values={
                    "room_number": room["room_number"],
                    "client_id": client_id,
                    "check_in": str(check_in),
                    "check_out": str(check_out),
                    "total_cost": str(total_cost),
                    "status": "booked",
                },
                cur=cur,
            )

            notify_roles(
                ("manager", "admin"),
                "BOOKING_CREATED",
                f"Новая бронь #{booking['id']} (номер {room['room_number']})",
                f"Оформлена бронь для {client['full_name']} с {check_in} по {check_out} на сумму {total_cost} ₽.",
                exclude_user_id=actor_id,
                cur=cur,
            )
            return booking
    except psycopg2.errors.ExclusionViolation:
        raise ValueError("Конфликт бронирования: даты пересекаются с существующей бронью (защита БД).")


def _change_booking_status(
    booking_id: int,
    expected_status: str,
    new_status: str,
    action_name: str,
    actor_id: int | None,
    actor_role: str | None = None,
) -> bool:
    with db_transaction() as cur:
        cur.execute(
            """
            SELECT b.*, r.room_number, c.full_name AS client_name
            FROM bookings b
            JOIN rooms r ON b.room_id = r.id
            JOIN clients c ON b.client_id = c.id
            WHERE b.id = %s
            FOR UPDATE
            """,
            (booking_id,),
        )
        booking = cur.fetchone()
        if not booking or booking["status"] != expected_status:
            return False

        if actor_role == "receptionist" and actor_id is not None and booking["created_by"] != actor_id:
            raise PermissionError("Администратор стойки может изменять только оформленные им бронирования.")

        cur.execute("UPDATE bookings SET status = %s WHERE id = %s", (new_status, booking_id))

        log_action(
            actor_id,
            action_name,
            "booking",
            booking_id,
            f"Бронь #{booking_id} (номер {booking['room_number']}): {expected_status} -> {new_status}",
            old_values={"status": expected_status},
            new_values={"status": new_status},
            cur=cur,
        )

        if new_status == "checked_in":
            notify_roles(
                ("manager",),
                "BOOKING_CHECKIN",
                f"Заселение по брони #{booking_id}",
                f"Гость {booking['client_name']} заселён в номер {booking['room_number']}.",
                exclude_user_id=actor_id,
                cur=cur,
            )
        elif new_status == "cancelled":
            if booking["created_by"] and booking["created_by"] != actor_id:
                create_notification(
                    booking["created_by"],
                    "BOOKING_CANCELLED",
                    f"Отменена ваша бронь #{booking_id}",
                    f"Бронирование номера {booking['room_number']} для {booking['client_name']} было отменено.",
                    cur=cur,
                )
            notify_roles(
                ("manager",),
                "BOOKING_CANCELLED",
                f"Отмена брони #{booking_id}",
                f"Бронирование номера {booking['room_number']} ({booking['client_name']}) отменено.",
                exclude_user_id=actor_id,
                cur=cur,
            )
        elif new_status == "completed":
            notify_roles(
                ("manager",),
                "BOOKING_COMPLETED",
                f"Завершено проживание #{booking_id}",
                f"Выезд гостя {booking['client_name']} из номера {booking['room_number']}. Сумма: {booking['total_cost']} ₽.",
                exclude_user_id=actor_id,
                cur=cur,
            )

        return True


def check_in_booking(booking_id: int, actor_id: int | None = None, actor_role: str | None = None) -> bool:
    return _change_booking_status(booking_id, "booked", "checked_in", "CHECK_IN", actor_id, actor_role)


def complete_booking(booking_id: int, actor_id: int | None = None, actor_role: str | None = None) -> bool:
    return _change_booking_status(booking_id, "checked_in", "completed", "COMPLETE_BOOKING", actor_id, actor_role)


def cancel_booking(booking_id: int, actor_id: int | None = None, actor_role: str | None = None) -> bool:
    return _change_booking_status(booking_id, "booked", "cancelled", "CANCEL_BOOKING", actor_id, actor_role)


def get_booking_history(
    client_id: int | None = None,
    room_id: int | None = None,
    status: str | None = None,
    category: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    search_query: str | None = None,
    sort_by: str = "created_at",
    sort_dir: str = "desc",
    viewer_user_id: int | None = None,
    viewer_role: str | None = None,
) -> list[dict]:
    conditions = []
    params = []

    if viewer_role == "receptionist" and viewer_user_id is not None:
        conditions.append("b.created_by = %s")
        params.append(viewer_user_id)

    if client_id is not None:
        conditions.append("b.client_id = %s")
        params.append(client_id)
    if room_id is not None:
        conditions.append("b.room_id = %s")
        params.append(room_id)
    if status:
        conditions.append("b.status = %s")
        params.append(status)
    if category:
        conditions.append("r.category = %s")
        params.append(category)
    if date_from is not None:
        conditions.append("b.check_in >= %s")
        params.append(date_from)
    if date_to is not None:
        conditions.append("b.check_out <= %s")
        params.append(date_to)
    if search_query:
        q = f"%{search_query.strip()}%"
        conditions.append(
            "(r.room_number ILIKE %s OR c.full_name ILIKE %s OR c.phone ILIKE %s OR COALESCE(u.full_name, '') ILIKE %s OR CAST(b.id AS TEXT) ILIKE %s)"
        )
        params.extend([q, q, q, q, q])

    allowed_sorts = {
        "created_at": "b.created_at",
        "check_in": "b.check_in",
        "check_out": "b.check_out",
        "total_cost": "b.total_cost",
        "room_number": "r.room_number",
        "status": "b.status",
    }
    order_col = allowed_sorts.get(sort_by, "b.created_at")
    order_dir = "ASC" if sort_dir.lower() == "asc" else "DESC"
    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    query = f"""
        SELECT b.*, r.room_number, r.category, r.is_active AS room_is_active,
               c.full_name AS client_name, c.phone AS client_phone, c.doc_number AS client_doc,
               u.full_name AS manager_name
        FROM bookings b
        JOIN rooms r ON b.room_id = r.id
        JOIN clients c ON b.client_id = c.id
        LEFT JOIN users u ON b.created_by = u.id
        {where_clause}
        ORDER BY {order_col} {order_dir}, b.id DESC
    """

    with db_transaction() as cur:
        cur.execute(query, tuple(params))
        return [dict(row) for row in cur.fetchall()]


def get_revenue_summary(date_from: date, date_to: date) -> dict:
    with db_transaction() as cur:
        cur.execute(
            """
            SELECT
                COUNT(*) AS bookings_count,
                COALESCE(SUM(total_cost), 0) AS total_revenue,
                COALESCE(SUM(check_out - check_in), 0) AS total_nights,
                COALESCE(AVG(total_cost), 0) AS avg_check
            FROM bookings
            WHERE status IN ('checked_in', 'completed')
              AND check_in >= %s
              AND check_in <= %s
            """,
            (date_from, date_to),
        )
        summary = dict(cur.fetchone())

        cur.execute(
            """
            SELECT
                COUNT(*) FILTER (WHERE status = 'cancelled') AS cancelled_count,
                COUNT(*) AS all_period_bookings
            FROM bookings
            WHERE check_in >= %s AND check_in <= %s
            """,
            (date_from, date_to),
        )
        extra = dict(cur.fetchone())
        summary["cancelled_count"] = extra["cancelled_count"]
        all_cnt = extra["all_period_bookings"] or 0
        summary["cancellation_rate"] = round((extra["cancelled_count"] / all_cnt) * 100, 1) if all_cnt > 0 else 0.0

        cur.execute("SELECT COUNT(*) AS active_rooms FROM rooms WHERE is_active = TRUE AND archived_at IS NULL")
        active_rooms = int(cur.fetchone()["active_rooms"])
        period_days = max((date_to - date_from).days + 1, 1)
        capacity_room_nights = active_rooms * period_days
        total_nights = int(summary["total_nights"] or 0)
        summary["occupancy_rate"] = (
            round(min((total_nights / capacity_room_nights) * 100, 100.0), 1)
            if capacity_room_nights > 0
            else 0.0
        )

        cur.execute(
            """
            SELECT r.category,
                   COUNT(b.id) AS count,
                   COALESCE(SUM(b.check_out - b.check_in), 0) AS nights,
                   COALESCE(SUM(b.total_cost), 0) AS revenue
            FROM bookings b
            JOIN rooms r ON b.room_id = r.id
            WHERE b.status IN ('checked_in', 'completed')
              AND b.check_in >= %s
              AND b.check_in <= %s
            GROUP BY r.category
            ORDER BY revenue DESC
            """,
            (date_from, date_to),
        )
        summary["by_category"] = [dict(row) for row in cur.fetchall()]

        cur.execute(
            """
            SELECT check_in::text AS day,
                   COUNT(*) AS bookings_count,
                   COALESCE(SUM(total_cost), 0) AS revenue
            FROM bookings
            WHERE status IN ('checked_in', 'completed')
              AND check_in >= %s
              AND check_in <= %s
            GROUP BY check_in
            ORDER BY check_in ASC
            """,
            (date_from, date_to),
        )
        summary["daily_trend"] = [dict(row) for row in cur.fetchall()]

        return summary

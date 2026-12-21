"""
Модуль бизнес-логики бронирований (modules/bookings.py).
Отвечает за проверку пересечения интервалов дат, вместимости и активности номера,
расчёт стоимости, транзакционное создание/заселение/завершение/отмену броней,
фильтрацию истории и расчёт выручки.
"""

from datetime import date
from decimal import Decimal
import psycopg2.errors
from storage.db import db_transaction
from modules.audit import log_action


def intervals_overlap(check_in_a: date, check_out_a: date, check_in_b: date, check_out_b: date) -> bool:
    """
    Проверяет пересечение двух полуинтервалов дат [check_in, check_out).
    Выезд одного гостя и заезд другого в один день не считаются пересечением.
    """
    return (check_in_a < check_out_b) and (check_out_a > check_in_b)


def validate_booking_dates(check_in: date, check_out: date) -> None:
    """Проверяет корректность дат: запрет бронирования задним числом и выезда <= заезда."""
    if check_in < date.today():
        raise ValueError("Бронирование задним числом запрещено (дата заезда меньше текущей).")
    if check_out <= check_in:
        raise ValueError("Дата выезда должна быть строго позже даты заезда.")


def calculate_total_cost(check_in: date, check_out: date, price_per_night: Decimal) -> Decimal:
    """Рассчитывает итоговую стоимость проживания по количеству ночей."""
    if check_out <= check_in:
        raise ValueError("Дата выезда должна быть строго позже даты заезда.")
    nights = (check_out - check_in).days
    return price_per_night * Decimal(nights)


def is_room_available(room_id: int, check_in: date, check_out: date, guests_count: int = 1) -> bool:
    """
    Проверяет доступность номера room_id на интервал [check_in, check_out):
    1. Номер существует и активен (is_active = TRUE).
    2. Вместимость номера достаточна (capacity >= guests_count).
    3. Отсутствуют брони со статусами ('booked', 'checked_in') на пересекающиеся даты.
    """
    if check_out <= check_in:
        return False

    with db_transaction() as cur:
        cur.execute("SELECT capacity, is_active FROM rooms WHERE id = %s", (room_id,))
        room = cur.fetchone()
        if not room or not room["is_active"] or room["capacity"] < guests_count:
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


def search_available_rooms(check_in: date, check_out: date, guests_count: int = 1) -> list[dict]:
    """Возвращает список свободных номеров на заданные даты с расчётом итоговой цены."""
    validate_booking_dates(check_in, check_out)
    with db_transaction() as cur:
        cur.execute(
            """
            SELECT r.*
            FROM rooms r
            WHERE r.is_active = TRUE
              AND r.capacity >= %s
              AND NOT EXISTS (
                  SELECT 1 FROM bookings b
                  WHERE b.room_id = r.id
                    AND b.status IN ('booked', 'checked_in')
                    AND b.check_in < %s
                    AND b.check_out > %s
              )
            ORDER BY r.price_per_night ASC, r.room_number ASC
            """,
            (guests_count, check_out, check_in),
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
    """
    Транзакционно создаёт бронирование со статусом 'booked':
    - Блокирует запись номера в БД (SELECT ... FOR UPDATE) от гонки запросов;
    - Проверяет is_active, вместимость и даты (запрет задним числом);
    - Опирается на EXCLUDE USING gist в PostgreSQL как второй рубеж защиты.
    """
    validate_booking_dates(check_in, check_out)
    if guests_count <= 0:
        raise ValueError("Количество гостей должно быть больше 0.")

    try:
        with db_transaction() as cur:
            cur.execute("SELECT * FROM rooms WHERE id = %s FOR UPDATE", (room_id,))
            room = cur.fetchone()
            if not room:
                raise ValueError("Указанный номер не существует.")
            if not room["is_active"]:
                raise ValueError("Номер недоступен для бронирования (выведен из фонда).")
            if room["capacity"] < guests_count:
                raise ValueError(f"Вместимость номера ({room['capacity']}) меньше количества гостей ({guests_count}).")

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
                f"Номер {room['room_number']}, {check_in} — {check_out}, сумма: {total_cost}",
                cur=cur,
            )
            return booking
    except psycopg2.errors.ExclusionViolation:
        raise ValueError("Конфликт бронирования: даты пересекаются с существующей бронью (защита БД).")


def _change_booking_status(booking_id: int, expected_status: str, new_status: str, action_name: str, actor_id: int | None) -> bool:
    """Внутренний метод для безопасного перевода статуса бронирования."""
    with db_transaction() as cur:
        cur.execute(
            """
            UPDATE bookings
            SET status = %s
            WHERE id = %s AND status = %s
            RETURNING id, room_id
            """,
            (new_status, booking_id, expected_status),
        )
        updated = cur.fetchone()
        if not updated:
            return False
        log_action(
            actor_id,
            action_name,
            "booking",
            booking_id,
            f"Статус изменён: {expected_status} -> {new_status}",
            cur=cur,
        )
        return True


def check_in_booking(booking_id: int, actor_id: int | None = None) -> bool:
    """Переводит бронь из статуса 'booked' в статус 'checked_in' при фактическом заселении."""
    return _change_booking_status(booking_id, "booked", "checked_in", "CHECK_IN", actor_id)


def complete_booking(booking_id: int, actor_id: int | None = None) -> bool:
    """Переводит бронь из статуса 'checked_in' в статус 'completed' при выезде гостя."""
    return _change_booking_status(booking_id, "checked_in", "completed", "COMPLETE_BOOKING", actor_id)


def cancel_booking(booking_id: int, actor_id: int | None = None) -> bool:
    """Отменяет бронь (только из статуса 'booked' -> 'cancelled'), освобождая даты."""
    return _change_booking_status(booking_id, "booked", "cancelled", "CANCEL_BOOKING", actor_id)


def get_booking_history(
    client_id: int | None = None,
    room_id: int | None = None,
    status: str | None = None,
) -> list[dict]:
    """
    Возвращает историю бронирований с фильтрацией по клиенту, номеру и статусу
    ('booked', 'checked_in', 'completed', 'cancelled').
    """
    conditions = []
    params = []

    if client_id is not None:
        conditions.append("b.client_id = %s")
        params.append(client_id)
    if room_id is not None:
        conditions.append("b.room_id = %s")
        params.append(room_id)
    if status:
        conditions.append("b.status = %s")
        params.append(status)

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    query = f"""
        SELECT b.*, r.room_number, r.category,
               c.full_name AS client_name, c.phone AS client_phone, c.doc_number AS client_doc,
               u.full_name AS manager_name
        FROM bookings b
        JOIN rooms r ON b.room_id = r.id
        JOIN clients c ON b.client_id = c.id
        LEFT JOIN users u ON b.created_by = u.id
        {where_clause}
        ORDER BY b.created_at DESC
    """

    with db_transaction() as cur:
        cur.execute(query, tuple(params))
        return list(cur.fetchall())


def get_revenue_summary(date_from: date, date_to: date) -> dict:
    """
    Формирует сводку по количеству проживаний, суммарной выручке и аналитике по категориям за период.
    В расчёт выручки включаются только брони со статусами 'checked_in' и 'completed'.
    """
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
            SELECT r.category,
                   COUNT(b.id) AS count,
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
        return summary

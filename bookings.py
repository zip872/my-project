"""
Модуль бизнес-логики бронирований (modules/bookings.py).
Отвечает за проверку пересечения интервалов дат, вместимости и активности номера,
расчёт стоимости, транзакционное создание/заселение/завершение/отмену броней,
фильтрацию истории и расчёт выручки.
"""

from datetime import date
from decimal import Decimal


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
    raise NotImplementedError("Реализуется совместно с storage/db.py")


def create_booking(
    room_id: int,
    client_id: int,
    check_in: date,
    check_out: date,
    guests_count: int = 1,
) -> dict:
    """
    Транзакционно создаёт бронирование со статусом 'booked':
    - Блокирует запись номера в БД (SELECT ... FOR UPDATE) от гонки запросов;
    - Проверяет is_active, вместимость и даты (запрет задним числом);
    - Опирается на EXCLUDE USING gist в PostgreSQL как второй рубеж защиты.
    """
    raise NotImplementedError("Реализуется совместно с storage/db.py")


def check_in_booking(booking_id: int) -> bool:
    """Переводит бронь из статуса 'booked' в статус 'checked_in' при фактическом заселении."""
    raise NotImplementedError("Реализуется совместно с storage/db.py")


def complete_booking(booking_id: int) -> bool:
    """Переводит бронь из статуса 'checked_in' в статус 'completed' при выезде гостя."""
    raise NotImplementedError("Реализуется совместно с storage/db.py")


def cancel_booking(booking_id: int) -> bool:
    """Отменяет бронь (только из статуса 'booked' -> 'cancelled'), освобождая даты."""
    raise NotImplementedError("Реализуется совместно с storage/db.py")


def get_booking_history(
    client_id: int | None = None,
    room_id: int | None = None,
    status: str | None = None,
) -> list[dict]:
    """
    Возвращает историю бронирований с фильтрацией по клиенту, номеру и статусу
    ('booked', 'checked_in', 'completed', 'cancelled').
    """
    raise NotImplementedError("Реализуется совместно с storage/db.py")


def get_revenue_summary(date_from: date, date_to: date) -> dict:
    """
    Формирует сводку по количеству проживаний и суммарной выручке за период.
    В расчёт выручки включаются только брони со статусами 'checked_in' и 'completed'.
    """
    raise NotImplementedError("Реализуется совместно с storage/db.py")

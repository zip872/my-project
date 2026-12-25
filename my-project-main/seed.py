"""
Скрипт инициализации базы данных и наполнения демонстрационными данными (seed.py).
Создаёт 30+ записей (пользователи с 3 ролями, активные и архивные номера, клиенты,
бронирования во всех статусах, уведомления и записи журнала действий).
"""

from datetime import date, timedelta
from decimal import Decimal
from storage.db import init_db, db_transaction
from modules.auth import hash_password


def seed_database(reset: bool = True) -> None:
    init_db()
    today = date.today()

    with db_transaction() as cur:
        if reset:
            cur.execute("TRUNCATE notifications, audit_log, bookings, clients, rooms, users RESTART IDENTITY CASCADE")

        users_data = [
            ("admin", hash_password("admin123"), "Соколов Артём Андреевич", "admin@hotel-kirov.ru", "admin", False),
            ("manager", hash_password("manager123"), "Морозова Елена Викторовна", "manager@hotel-kirov.ru", "manager", False),
            ("reception1", hash_password("recep123"), "Волкова Анна Сергеевна", "recep1@hotel-kirov.ru", "receptionist", False),
            ("reception2", hash_password("recep123"), "Козлов Дмитрий Игоревич", "recep2@hotel-kirov.ru", "receptionist", False),
            ("blocked_user", hash_password("block123"), "Петров Олег Николаевич", "petrov@hotel-kirov.ru", "receptionist", True),
        ]
        user_ids = {}
        for uname, pwd, fname, email, role, blocked in users_data:
            cur.execute(
                """
                INSERT INTO users (username, password_hash, full_name, email, role, is_blocked)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (uname, pwd, fname, email, role, blocked),
            )
            user_ids[uname] = cur.fetchone()["id"]

        rooms_data = [
            ("101", "Стандарт", 1, Decimal("2800.00"), True, None),
            ("102", "Стандарт", 2, Decimal("3400.00"), True, None),
            ("103", "Стандарт", 2, Decimal("3500.00"), True, None),
            ("104", "Стандарт", 3, Decimal("4100.00"), True, None),
            ("201", "Комфорт", 2, Decimal("4900.00"), True, None),
            ("202", "Комфорт", 2, Decimal("5100.00"), True, None),
            ("203", "Комфорт", 3, Decimal("5600.00"), True, None),
            ("204", "Семейный", 4, Decimal("6800.00"), True, None),
            ("301", "Люкс", 2, Decimal("8500.00"), True, None),
            ("302", "Люкс", 3, Decimal("9400.00"), True, None),
            ("401", "Апартаменты", 4, Decimal("12500.00"), True, None),
            ("105", "Стандарт", 2, Decimal("3200.00"), False, today - timedelta(days=12)),
            ("303", "Люкс", 2, Decimal("8200.00"), False, today - timedelta(days=5)),
        ]
        room_ids = {}
        for rnum, cat, cap, price, active, arch_at in rooms_data:
            cur.execute(
                """
                INSERT INTO rooms (room_number, category, capacity, price_per_night, is_active, archived_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (rnum, cat, cap, price, active, arch_at),
            )
            room_ids[rnum] = (cur.fetchone()["id"], price)

        clients_data = [
            ("Иванов Иван Петрович", "+79120001101", "ivanov@mail.ru", "3314 567890"),
            ("Смирнова Ольга Алексеевна", "+79120001102", "smirnova@yandex.ru", "3315 112233"),
            ("Кузнецов Павел Дмитриевич", "+79120001103", "kuznetsov@gmail.com", "3316 445566"),
            ("Попова Татьяна Владимировна", "+79120001104", "popova@mail.ru", "3317 778899"),
            ("Васильев Андрей Николаевич", "+79120001105", "vasiliev@bk.ru", "3318 990011"),
            ("Новикова Мария Сергеевна", "+79120001106", "novikova@yandex.ru", "3319 223344"),
            ("Фёдоров Сергей Михайлович", "+79120001107", "fedorov@gmail.com", "3320 556677"),
            ("Михайлова Екатерина Юрьевна", "+79120001108", "mikhailova@mail.ru", "3321 889900"),
            ("Беляев Максим Олегович", "+79120001109", "belyaev@yandex.ru", "4510 123123"),
            ("Тарасова Наталья Игоревна", "+79120001110", "tarasova@mail.ru", "4511 456456"),
        ]
        client_ids = []
        for cname, phone, email, doc in clients_data:
            cur.execute(
                """
                INSERT INTO clients (full_name, phone, email, doc_number)
                VALUES (%s, %s, %s, %s)
                RETURNING id
                """,
                (cname, phone, email, doc),
            )
            client_ids.append(cur.fetchone()["id"])

        bookings_plan = [
            ("101", 0, "reception1", 1, today - timedelta(days=18), today - timedelta(days=15), "completed"),
            ("102", 1, "reception1", 2, today - timedelta(days=16), today - timedelta(days=13), "completed"),
            ("201", 2, "reception2", 2, today - timedelta(days=14), today - timedelta(days=10), "completed"),
            ("301", 3, "manager", 2, today - timedelta(days=12), today - timedelta(days=9), "completed"),
            ("204", 4, "reception1", 4, today - timedelta(days=10), today - timedelta(days=7), "completed"),
            ("401", 5, "admin", 3, today - timedelta(days=9), today - timedelta(days=6), "completed"),
            ("103", 6, "reception2", 2, today - timedelta(days=8), today - timedelta(days=5), "completed"),
            ("302", 7, "reception1", 2, today - timedelta(days=7), today - timedelta(days=4), "completed"),
            ("202", 8, "reception2", 2, today - timedelta(days=6), today - timedelta(days=3), "completed"),
            ("104", 9, "reception1", 3, today - timedelta(days=5), today - timedelta(days=2), "completed"),
            ("101", 1, "reception1", 1, today - timedelta(days=2), today + timedelta(days=2), "checked_in"),
            ("201", 3, "reception2", 2, today - timedelta(days=1), today + timedelta(days=3), "checked_in"),
            ("301", 5, "manager", 2, today - timedelta(days=1), today + timedelta(days=4), "checked_in"),
            ("401", 7, "reception1", 4, today, today + timedelta(days=3), "checked_in"),
            ("102", 0, "reception1", 2, today + timedelta(days=1), today + timedelta(days=4), "booked"),
            ("103", 2, "reception2", 2, today + timedelta(days=2), today + timedelta(days=5), "booked"),
            ("202", 4, "reception1", 2, today + timedelta(days=3), today + timedelta(days=7), "booked"),
            ("203", 6, "reception2", 3, today + timedelta(days=4), today + timedelta(days=8), "booked"),
            ("204", 8, "manager", 4, today + timedelta(days=5), today + timedelta(days=9), "booked"),
            ("302", 9, "reception1", 2, today + timedelta(days=6), today + timedelta(days=10), "booked"),
            ("104", 1, "reception2", 2, today + timedelta(days=2), today + timedelta(days=4), "cancelled"),
            ("203", 3, "reception1", 2, today + timedelta(days=1), today + timedelta(days=3), "cancelled"),
        ]

        for rnum, c_idx, uname, guests, d_in, d_out, status in bookings_plan:
            rid, price = room_ids[rnum]
            nights = (d_out - d_in).days
            total = price * Decimal(nights)
            cur.execute(
                """
                INSERT INTO bookings (room_id, client_id, created_by, guests_count, check_in, check_out, total_cost, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (rid, client_ids[c_idx], user_ids[uname], guests, d_in, d_out, total, status),
            )

        cur.execute(
            """
            INSERT INTO audit_log (user_id, action, entity_type, entity_id, status, details)
            VALUES
                (%s, 'INIT_SYSTEM', 'system', NULL, 'SUCCESS', 'Инициализация демонстрационных данных (30+ записей)'),
                (%s, 'ARCHIVE_ROOM', 'room', %s, 'SUCCESS', 'Номер 105 переведён в архив на плановый ремонт'),
                (%s, 'ARCHIVE_ROOM', 'room', %s, 'SUCCESS', 'Номер 303 переведён в архив')
            """,
            (user_ids["admin"], user_ids["manager"], room_ids["105"][0], user_ids["admin"], room_ids["303"][0]),
        )

        cur.execute(
            """
            INSERT INTO notifications (user_id, event_type, title, message, is_read)
            VALUES
                (%s, 'BOOKING_CREATED', 'Новое бронирование номера 102', 'Оформлена бронь для Иванов И.П. на 3 ночи.', FALSE),
                (%s, 'ROOM_ARCHIVED', 'Номер 303 переведён в архив', 'Номер 303 (Люкс) выведен из активного фонда.', FALSE),
                (%s, 'BOOKING_CHECKIN', 'Заселение гостя в номер 401', 'Гость Михайлова Е.Ю. заселена в апартаменты 401.', FALSE),
                (%s, 'BOOKING_CANCELLED', 'Отмена бронирования #21', 'Клиент Смирнова О.А. отменила бронь номера 104.', FALSE)
            """,
            (user_ids["manager"], user_ids["manager"], user_ids["admin"], user_ids["reception1"]),
        )


if __name__ == "__main__":
    seed_database(reset=True)
    print("База данных успешно инициализирована демонстрационными данными.")

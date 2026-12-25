"""
Конфигурация приложения «Система бронирования гостиницы» (config.py).
"""

import os


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "hotel-booking-secret-key-2026-dev")
    DB_HOST = os.environ.get("DB_HOST", "localhost")
    DB_PORT = int(os.environ.get("DB_PORT", 5432))
    DB_NAME = os.environ.get("DB_NAME", "hotel_booking")
    DB_USER = os.environ.get("DB_USER", "postgres")
    DB_PASSWORD = os.environ.get("DB_PASSWORD", "12345")

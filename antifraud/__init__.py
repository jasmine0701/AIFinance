"""FinGuard Antifraud — проверка отчётности заёмщика МСБ на признаки фальсификации."""
from .engine import analyze
from .loader import InputError, load_workbook

__all__ = ["analyze", "load_workbook", "InputError"]

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
import typing as ty


class Keyboard:
    """Inline-клавиатура, которая сама раскладывает кнопки по рядам"""

    def __init__(self, row_width: int = 3):
        self._row_width = row_width
        self._rows: ty.List[ty.List[InlineKeyboardButton]] = []

    def insert(self, button: InlineKeyboardButton) -> "Keyboard":
        """Добавить кнопку в последний ряд, а если он заполнен - в новый"""
        if self._rows and len(self._rows[-1]) < self._row_width:
            self._rows[-1].append(button)
            return self
        return self.row(button)

    def add(self, *buttons: InlineKeyboardButton) -> "Keyboard":
        """Добавить кнопки, начиная с нового ряда, не больше row_width в каждом"""
        for start in range(0, len(buttons), self._row_width):
            self.row(*buttons[start:start + self._row_width])
        return self

    def row(self, *buttons: InlineKeyboardButton) -> "Keyboard":
        """Добавить один ряд любой длины"""
        self._rows.append(list(buttons))
        return self

    def markup(self) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(inline_keyboard=self._rows)

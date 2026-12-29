from aiogram.filters.callback_data import CallbackData
import typing as ty


class MenuCallback(CallbackData, prefix="menu"):
    """
    Данные кнопок меню. Кнопки остаются в чатах у пользователей, поэтому менять этот формат нельзя
    """
    level: str
    bot_id: str
    operation: str
    chat: str


def menu_data(level: ty.Union[int, str], bot_id: ty.Union[int, str], operation: str, chat: ty.Union[int, str]) -> str:
    return MenuCallback(level=str(level), bot_id=str(bot_id), operation=str(operation), chat=str(chat)).pack()

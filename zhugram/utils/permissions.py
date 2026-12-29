from aiogram import BaseMiddleware, types
from aiogram.dispatcher.flags import get_flag
import typing as ty
from locales.locale import _


class AccessMiddleware(BaseMiddleware):
    """
    Пропускает к хендлерам только пользователей из списка. Хендлеры с флагом access_public обрабатываются, даже если
    пользователь не является владельцем бота (например, команда /help)

    Должен быть inner middleware сообщений и кнопок: только ему известно, какой хендлер выбран
    """

    def __init__(self, access_chat_ids: ty.Optional[ty.Iterable[int]]):
        self._access_chat_ids = access_chat_ids

    async def __call__(self, handler: ty.Callable, event: ty.Union[types.Message, types.CallbackQuery], data: dict):
        if not self._access_chat_ids:  # Администраторы бота вообще не указаны
            return await handler(event, data)

        if get_flag(data, "access_public"):  # Эта команда разрешена всем пользователям
            return await handler(event, data)

        is_message = isinstance(event, types.Message)
        chat = event.chat if is_message else event.message.chat
        if chat.id in self._access_chat_ids:
            return await handler(event, data)

        if is_message:
            await event.answer(_("Владелец бота ограничил доступ к этому функционалу 😞"))
        else:
            await event.answer(_("Владелец бота ограничил доступ к этому функционалу😞"))

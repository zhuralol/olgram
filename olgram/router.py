from aiogram import Dispatcher, Bot
from aiogram.fsm.storage.memory import MemoryStorage
from .settings import BotSettings


bot = Bot(BotSettings.token())
dp = Dispatcher(storage=MemoryStorage())

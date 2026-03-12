import asyncio
import sys
import logging
from typing import Optional, Dict, Any
from pathlib import Path
import subprocess
import httpx
import datetime

# Настройка event loop для Windows
if sys.platform == 'win32':
    from asyncio import WindowsSelectorEventLoopPolicy
    asyncio.set_event_loop_policy(WindowsSelectorEventLoopPolicy())

from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, CallbackQuery
from aiogram.client.bot import DefaultBotProperties
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from pydantic import BaseModel
from pydantic_settings import BaseSettings
from openai import OpenAI

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler('bot.log', encoding='utf-8')
    ]
)
logger = logging.getLogger(__name__)

class Settings(BaseSettings):
    token: str
    chat_id: Optional[str] = None
    proxy_url: Optional[str] = None
    openai_api_key: str
    openai_model: str
    openai_max_tokens: int
    openweather_api_key: str  # Ключ для OpenWeatherMap API
    latitude: str             # Широта
    longitude: str            # Долгота

    class Config:
        env_file = ".env"
        env_file_encoding = 'utf-8'

class MenuStructure:
    def __init__(self):
        self.structure: Dict[str, Any] = {
            "main_menu": {
                "⚙️ Администрирование": {
                    "callback": "admin_section",
                    "items": {
                        "🌐 Проверка скорости интернета": {"callback": "check_internet", "script": "C:/RIB_IT/scripts/monitor/speed.py"},
                        "👤 Неактивные учетные записи": {"callback": "inactive_accounts", "script": "C:/RIB_IT/scripts/monitor/ad_old.py"},
                        "🔒 Неудачные попытки входа": {"callback": "failed_logins", "script": "C:/RIB_IT/scripts/monitor/j_secure.py"},
                        "🎯 Критические ошибки": {"callback": "server_errors", "script": "C:/RIB_IT/scripts/monitor/errors.py"},
                        "💻 Информация о сервере": {"callback": "server_info", "script": "C:/RIB_IT/scripts/monitor/info_srv.py"},
                        "🔄 Состояние сервера": {"callback": "server_status", "script": "C:/RIB_IT/scripts/monitor/status_srv.py"},
                        "📝 Проверка окончания ЭЦП": {"callback": "check_certificates", "script": "C:/RIB_IT/scripts/monitor/check_cer/check_crt.py"},
                        "💾 Проверка бэкапов": {"callback": "check_backups", "script": "C:/RIB_IT/scripts/monitor/backup.py"},
                        "🔧 Техработы в ЦИТ": {"callback": "check_teh", "script": "C:/RIB_IT/scripts/monitor/teh.py"},
                        "🕹 Ассистент": {"callback": "check_ass", "script": "C:/RIB_IT/scripts/monitor/ass_id.py"}
                    }
                },
                "📚 База знаний": {
                    "callback": "knowledge_base",
                    "items": {
                        "🔗 Инструкции РИБ": {"callback": "link1", "url": "https://drive.google.com/drive/u/0/folders/15E3rYjgWBRo20LNt-RBoGiWC38Yae7uR"},
                        "🔗 Инструкции Общие": {"callback": "link2", "url": "https://drive.google.com/drive/folders/12RN-WIZl9ycg8t8fnZZF9GGMW0Qcv8B"},
                        "🖨 МФУ и принтеры": {"callback": "catridges", "script": "C:/RIB_IT/scripts/monitor/catriges.py"}
                    }
                },
                "🌤️ Погода": {  # Новый пункт
                    "callback": "weather_forecast",
                    "items": {}
                }
            }
        }

    def get_main_menu_markup(self) -> InlineKeyboardMarkup:
        """Создание главного меню"""
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=name, callback_data=data['callback'])]
            for name, data in self.structure['main_menu'].items()
        ])

    def create_submenu_markup(self, section_data: dict, include_back: bool = False) -> InlineKeyboardMarkup:
        """Создание подменю"""
        buttons = []
        if 'items' in section_data and section_data['items']:
            for name, data in section_data['items'].items():
                if 'url' in data and data['url']:
                    buttons.append([InlineKeyboardButton(text=name, url=data['url'])])
                else:
                    buttons.append([InlineKeyboardButton(text=name, callback_data=data['callback'])])

        if include_back:
            buttons.append([InlineKeyboardButton(text='↩️ Назад', callback_data='back_to_main')])
        return InlineKeyboardMarkup(inline_keyboard=buttons)

class BotHandler:
    def __init__(self, config: Settings):
        self.config = config
        self.menu = MenuStructure()

        bot_settings = DefaultBotProperties(parse_mode="HTML")
        self.bot = Bot(token=config.token, default=bot_settings)

        self.dp = Dispatcher(storage=MemoryStorage())

        if config.proxy_url:
            try:
                transport = httpx.HTTPTransport(proxy=config.proxy_url)
                httpx_client = httpx.Client(
                    transport=transport,
                    verify=False,
                    timeout=60.0
                )
                self.openai_client = OpenAI(
                    api_key=config.openai_api_key,
                    http_client=httpx_client
                )
                logger.info(f"OpenAI client initialized with proxy: {config.proxy_url}")
            except Exception as e:
                logger.error(f"Ошибка при настройке прокси для OpenAI: {e}")
                self.openai_client = OpenAI(api_key=config.openai_api_key)
                logger.warning("Использую OpenAI без прокси из-за ошибки конфигурации")
        else:
            self.openai_client = OpenAI(api_key=config.openai_api_key)
            logger.info("OpenAI client initialized without proxy")

        self.setup_handlers()

    def setup_handlers(self):
        """Настройка обработчиков"""
        self.dp.message.register(self.start_command, Command("rib"))
        self.dp.message.register(self.chat_command, Command("чат"))
        self.dp.callback_query.register(self.callback_handler)
        if self.config.chat_id:
            self.dp.update.outer_middleware(self.chat_id_middleware)

    async def chat_id_middleware(self, handler, event: types.Update, data: dict):
        """Middleware для проверки CHAT_ID"""
        if isinstance(event, types.Message):
            user_id = event.from_user.id
        elif isinstance(event, types.CallbackQuery):
            user_id = event.from_user.id
        else:
            return await handler(event, data)
        if str(user_id) != self.config.chat_id:
            logger.warning(f"Неавторизованный доступ от пользователя ID: {user_id}")
            return
        return await handler(event, data)

    async def start_command(self, message: types.Message):
        """Обработчик команды /rib"""
        await message.answer(
            "👋 Добро пожаловать в систему управления!\nВыберите нужный раздел меню:",
            reply_markup=self.menu.get_main_menu_markup()
        )

    async def chat_command(self, message: types.Message):
        """Обработчик команды /чат"""
        try:
            text = message.text.split(maxsplit=1)[1] if len(message.text.split()) > 1 else None
            if not text:
                await message.answer("Пожалуйста, введите текст после команды /чат.")
                return

            initial_message = await message.reply("Обрабатываю ваш запрос...")
            response = await self.get_chatgpt_response(text)
            await initial_message.edit_text(response)

        except Exception as e:
            logger.error(f"Ошибка при обработке команды /чат: {e}")
            await message.answer("Произошла ошибка при обработке запроса.")

    async def get_chatgpt_response(self, text: str) -> str:
        """Получение ответа от ChatGPT"""
        try:
            response = self.openai_client.chat.completions.create(
                model=self.config.openai_model,
                messages=[{"role": "user", "content": text}],
                max_tokens=self.config.openai_max_tokens,
            )
            return response.choices[0].message.content.strip()
        except Exception as e:
            logger.error(f"Ошибка при запросе к ChatGPT: {e}", exc_info=True)
            return f"Произошла ошибка при запросе к ChatGPT: {str(e)}"

    async def get_weather_forecast(self) -> str:
        """Получение текущей погоды в городе Сыктывкар"""
        try:
            url = "https://api.openweathermap.org/data/2.5/weather"
            params = {
                "lat": self.config.latitude,
                "lon": self.config.longitude,
                "units": "metric",
                "lang": "ru",
                "appid": self.config.openweather_api_key,
            }

            async with httpx.AsyncClient() as client:
                response = await client.get(url, params=params)
                response.raise_for_status()
                data = response.json()

            city = "Сыктывкар"  # Название города
            weather_description = data["weather"][0]["description"]
            temp = data["main"]["temp"]
            feels_like = data["main"]["feels_like"]
            wind_speed = data["wind"].get("speed", "Нет данных")
            sunrise = datetime.datetime.fromtimestamp(data["sys"]["sunrise"]).strftime("%H:%M")
            sunset = datetime.datetime.fromtimestamp(data["sys"]["sunset"]).strftime("%H:%M")
            clouds = data["clouds"]["all"]
            humidity = data["main"]["humidity"]
            pressure = data["main"]["pressure"]

            forecast = (
                f"🌤️ Текущая погода в {city}:\n\n"
                f"Описание: {weather_description}\n"
                f"Температура: {temp}°C\n"
                f"Ощущается как: {feels_like}°C\n"
                f"Скорость ветра: {wind_speed} м/с\n"
                f"Облачность: {clouds}%\n"
                f"Влажность: {humidity}%\n"
                f"Давление: {pressure} гПа\n"
                f"Восход: {sunrise}\n"
                f"Закат: {sunset}"
            )

            return forecast

        except Exception as e:
            logger.error(f"Ошибка при получении прогноза погоды: {e}", exc_info=True)
            return "Не удалось получить текущую погоду."

    async def callback_handler(self, callback: CallbackQuery):
        """Обработчик нажатий на кнопки"""
        try:
            if callback.data == 'back_to_main':
                await callback.message.edit_text(
                    "Выберите раздел:",
                    reply_markup=self.menu.get_main_menu_markup()
                )
                await callback.answer()
                return

            if callback.data == 'weather_forecast':  # Обработка пункта "Погода"
                await callback.message.edit_text("📈 Загрузка текущей погоды...")
                forecast = await self.get_weather_forecast()

                back_button = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="↩️ В главное меню", callback_data="back_to_main")]
                ])

                await callback.message.edit_text(f"{forecast}", reply_markup=back_button)
                await callback.answer()
                return

            for section_name, section_data in self.menu.structure['main_menu'].items():
                if callback.data == section_data['callback']:
                    markup = self.menu.create_submenu_markup(section_data, include_back=True)
                    await callback.message.edit_text(
                        f"{section_name}:\nВыберите действие:",
                        reply_markup=markup
                    )
                    await callback.answer()
                    return

                if 'items' in section_data:
                    for subsection_name, subsection_data in section_data['items'].items():
                        if callback.data == subsection_data['callback'] and 'script' in subsection_data:
                            await self.run_script(callback, subsection_data['script'])
                            return

        except Exception as e:
            logger.error(f"Error in callback handler: {e}")
            await callback.answer("Произошла ошибка.")

    async def run_script(self, callback: CallbackQuery, script_path: str):
        """Запуск скрипта как отдельного процесса"""
        try:
            process = subprocess.Popen(
                ['python', script_path],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NEW_CONSOLE
            )
            asyncio.create_task(self._monitor_process(process, script_path))
            await callback.answer()

        except FileNotFoundError as e:
            logger.error(f"Script not found: {script_path}. Error: {e}")
            await callback.answer("Скрипт не найден")
        except Exception as e:
            logger.error(f"Error while running script {script_path}: {e}")
            await callback.answer("Ошибка при запуске скрипта")

    async def _monitor_process(self, process: subprocess.Popen, script_path: str):
        """Фоновый мониторинг процесса"""
        try:
            stdout, stderr = await asyncio.get_event_loop().run_in_executor(None, process.communicate)
            if stdout:
                logger.info(f"stdout: {stdout.decode('utf-8', errors='ignore')}")
            if stderr:
                logger.error(f"stderr: {stderr.decode('utf-8', errors='ignore')}")
            if process.returncode == 0:
                logger.info(f"Script {script_path} completed successfully")
            else:
                logger.error(f"Script {script_path} failed with return code: {process.returncode}")
        except Exception as e:
            logger.error(f"Error while monitoring script {script_path}: {e}")

    async def start(self):
        """Запуск бота"""
        try:
            logger.info('Starting bot...')
            await self.bot.delete_webhook(drop_pending_updates=True)
            await self.dp.start_polling(self.bot, skip_updates=True)
        except Exception as e:
            logger.exception(f'Error occurred: {e}')
            if hasattr(self.bot, 'session') and self.bot.session:
                await self.bot.session.close()
            sys.exit(1)

async def main():
    """Точка входа"""
    config = Settings()
    handler = BotHandler(config)
    try:
        await handler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped!")
    except Exception as e:
        logger.exception(f"Unexpected error: {e}")
        sys.exit(1)

if __name__ == '__main__':
    asyncio.run(main())
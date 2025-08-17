import os
import logging
from datetime import datetime
from functools import wraps
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from webdav3.client import Client
import io
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
AUTHORIZED_USER_ID = int(os.getenv("AUTHORIZED_USER_ID", "-1"))
WEBDAV_CONFIG = {
    'webdav_hostname': os.getenv("WEBDAV_HOSTNAME"),
    'webdav_login': os.getenv("WEBDAV_LOGIN"),
    'webdav_password': os.getenv("WEBDAV_PASSWORD")
}

OBSIDIAN_NOTES_PATH = os.getenv("OBSIDIAN_NOTES_PATH")
NOTES_DIR = os.getenv("NOTES_DIR", "telegram/")
SAVE_DIR = os.path.join(OBSIDIAN_NOTES_PATH, NOTES_DIR)


class ObsidianBot:
    def __init__(self):
        self.webdav_client = Client(WEBDAV_CONFIG)
        self.setup_directories()

    def setup_directories(self):
        """Создаем необходимые директории если их нет"""
        try:
            if not self.webdav_client.check(SAVE_DIR):
                self.webdav_client.mkdir(SAVE_DIR)
                logger.info(f"Создана директория: {SAVE_DIR}")
        except Exception as e:
            logger.error(f"Ошибка создания директорий: {e}")

    def create_note_filename(self, message_text: str) -> str:
        """Создаем имя файла на основе содержимого и даты"""
        message_text = message_text.split('\n')[0]  # Берем только первую строку
        # Берем первые 30 символов для имени файла
        clean_text = "".join(c for c in message_text[:30] if c.isalnum() or c in (' ', '-', '_')).rstrip()
        if not clean_text:
            clean_text = f"Note_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        return f"{clean_text}.md"

    def format_message_as_markdown(self, message) -> str:
        """Форматируем сообщение как Markdown заметку"""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        user = message.from_user

        markdown_content = \
            f"""## Метаданные
- **Дата создания:** {timestamp}
- **Username:** @{user.username or 'Не указан'}
## Содержимое

{message.text}

---
*Заметка создана автоматически через Telegram Bot*
"""
        return markdown_content

    async def save_note_to_webdav(self, content: str, filename: str) -> bool:
        """Сохраняем заметку в WebDAV"""
        try:
            file_buffer = io.BytesIO(content.encode('utf-8'))

            remote_path = os.path.join(SAVE_DIR, filename)

            self.webdav_client.upload_to(file_buffer, remote_path)
            logger.info(f"Заметка сохранена: {remote_path}")
            return True

        except Exception as e:
            logger.error(f"Ошибка сохранения заметки: {e}")
            return False


obsidian_bot = ObsidianBot()


def check_authorization(user_id: int) -> bool:
    """Проверяет, авторизован ли пользователь для использования бота"""
    return user_id == AUTHORIZED_USER_ID


async def unauthorized_access(update: Update) -> None:
    """Отправляет сообщение о недостатке прав доступа"""
    await update.message.reply_text(
        "🚫 У вас нет доступа к этому боту.\n"
        f"Ваш ID: {update.effective_user.id}\n"
    )


def require_authorization(func):
    """Декоратор для проверки авторизации пользователя"""

    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        if not check_authorization(update.effective_user.id):
            await unauthorized_access(update)
            return
        return await func(update, context, *args, **kwargs)

    return wrapper


@require_authorization
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    welcome_text = """
🤖 Добро пожаловать в Obsidian Bot!

Этот бот сохраняет ваши сообщения как заметки в Markdown формате в ваше Obsidian хранилище.

**Команды:**
/start - Показать это сообщение
/help - Справка
/status - Проверить подключение к WebDAV

**Использование:**
Просто отправьте любое текстовое сообщение, и оно будет сохранено как заметка в вашем Obsidian хранилище.
    """
    await update.message.reply_text(welcome_text)


@require_authorization
async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    help_text = """
📚 **Справка по использованию бота**

**Что делает бот:**
- Принимает ваши текстовые сообщения
- Форматирует их как Markdown заметки
- Сохраняет в Obsidian хранилище через WebDAV
- Синхронизируется с Яндекс.Диском

**Формат заметок:**
- Заголовок из первых слов сообщения
- Метаданные (дата, автор, источник)
- Полный текст сообщения
- Markdown форматирование"""
    await update.message.reply_text(help_text)


@require_authorization
async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        obsidian_bot.webdav_client.check("/")
        status_text = "✅ Подключение к WebDAV активно\n✅ Бот готов к работе"
    except Exception as e:
        status_text = f"❌ Ошибка подключения"
        logger.error(f"Ошибка подключения к WebDAV: {e}")

    await update.message.reply_text(status_text)


@require_authorization
async def save_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Обработчик текстовых сообщений"""
    message = update.message

    processing_msg = await message.reply_text("📝 Сохраняю заметку...")

    try:
        markdown_content = obsidian_bot.format_message_as_markdown(message)

        filename = obsidian_bot.create_note_filename(message.text)

        success = await obsidian_bot.save_note_to_webdav(markdown_content, filename)

        if success:
            success_text = f"✅ Заметка сохранена!\n📁 Файл: `{filename}`"
            await processing_msg.edit_text(success_text, parse_mode='Markdown')
        else:
            await processing_msg.edit_text("❌ Ошибка сохранения заметки. Попробуйте еще раз.")

    except Exception as e:
        logger.error(f"Ошибка обработки сообщения: {e}")
        await processing_msg.edit_text("❌ Произошла ошибка при обработке сообщения.")


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Обработчик ошибок"""
    logger.error(f"Exception while handling an update: {context.error}")


def main() -> None:
    application = Application.builder().token(TELEGRAM_TOKEN).build()

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("status", status))

    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, save_message))

    application.add_error_handler(error_handler)

    logger.info("Запускаем Obsidian Telegram Bot...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == '__main__':
    main()

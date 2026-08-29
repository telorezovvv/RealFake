import logging
import json
import os
import re
from datetime import datetime, timedelta, timezone
import asyncio
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes, CallbackQueryHandler
from telegram.error import BadRequest
from pyrogram import Client
from pyrogram.errors import UsernameInvalid, UsernameNotOccupied, FloodWait, UserNotParticipant, ChatAdminRequired

# --- НАСТРОЙКИ ---
BOT_TOKEN = "8580231176:AAE3CBCuNbvGbSZbepjVpuMY5TUKD_oA0C4"
API_ID = 30084457  # Твой API_ID
API_HASH = "5aa966da6a3bb642e2c49c6ee3917216"  # Твой API_HASH
CHANNEL_ID = -1004443036308  # ID канала (с минусом!)
CHANNEL_LINK = "https://t.me/+5slr_856RjtkNmEy"
DAILY_LIMIT = 5
REFERRAL_BONUS = 2

# --- ВРЕМЯ (БЕЗ PYTZ) ---
# Московское время UTC+3
MOSCOW_TZ = timezone(timedelta(hours=3))

def get_moscow_time():
    """Возвращает текущее время по Москве"""
    return datetime.now(MOSCOW_TZ)

# Включаем логирование
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# --- ИНИЦИАЛИЗАЦИЯ PYROGRAM ---
pyro_client = Client(
    "my_bot_session",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN,
    workers=1,
    parse_mode="html"
)

# --- РАБОТА С ДАННЫМИ ПОЛЬЗОВАТЕЛЕЙ ---
DATA_FILE = "users_data.json"

def load_data():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {}

def save_data(data):
    with open(DATA_FILE, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def get_user_data(user_id):
    data = load_data()
    user_id_str = str(user_id)
    
    if user_id_str not in data:
        data[user_id_str] = {
            "requests": 0,
            "bonus_requests": 0,
            "last_reset": get_moscow_time().strftime("%Y-%m-%d"),
            "referrals": [],
            "referred_by": None,
            "first_name": ""
        }
        save_data(data)
    
    return data, data[user_id_str]

def reset_daily_requests(user_id):
    data, user_data = get_user_data(user_id)
    current_date = get_moscow_time().strftime("%Y-%m-%d")
    
    if user_data["last_reset"] != current_date:
        user_data["requests"] = 0
        user_data["last_reset"] = current_date
        save_data(data)
        return True
    return False

def get_remaining_requests(user_id):
    reset_daily_requests(user_id)
    data, user_data = get_user_data(user_id)
    
    total_limit = DAILY_LIMIT + user_data.get("bonus_requests", 0)
    used = user_data.get("requests", 0)
    return total_limit - used

def add_request(user_id):
    data, user_data = get_user_data(user_id)
    user_data["requests"] = user_data.get("requests", 0) + 1
    save_data(data)

def add_bonus_requests(user_id, count):
    data, user_data = get_user_data(user_id)
    user_data["bonus_requests"] = user_data.get("bonus_requests", 0) + count
    save_data(data)

def add_referral(user_id, referrer_id):
    data, user_data = get_user_data(user_id)
    if "referrals" not in user_data:
        user_data["referrals"] = []
    if referrer_id not in user_data["referrals"]:
        user_data["referrals"].append(referrer_id)
        save_data(data)
        return True
    return False

# --- ПРОВЕРКА ПОДПИСКИ ---
async def check_subscription(user_id):
    try:
        member = await pyro_client.get_chat_member(CHANNEL_ID, user_id)
        status = str(member.status) if member.status else None
        
        logger.info(f"🔍 Статус для {user_id}: {status}")
        
        if status and ('owner' in status.lower() or 
                      'creator' in status.lower() or 
                      'administrator' in status.lower() or 
                      'member' in status.lower()):
            logger.info(f"✅ Пользователь {user_id} ПОДПИСАН")
            return True
        else:
            logger.info(f"❌ Пользователь {user_id} НЕ ПОДПИСАН")
            return False
        
    except UserNotParticipant:
        logger.info(f"❌ Пользователь {user_id} не участник канала")
        return False
    except ChatAdminRequired:
        logger.error(f"❌ Бот не администратор канала!")
        return False
    except Exception as e:
        logger.error(f"❌ Ошибка проверки подписки: {e}")
        return False

# --- ФУНКЦИЯ ПРОВЕРКИ АККАУНТА (С ОТЛАДКОЙ) ---
async def get_user_info(username):
    try:
        user = await pyro_client.get_users(f"@{username}")
        
        # ОТЛАДКА: выводим полную информацию о пользователе
        logger.info(f"📋 Данные о пользователе @{username}:")
        logger.info(f"   ID: {user.id}")
        logger.info(f"   First name: {user.first_name}")
        logger.info(f"   Last name: {user.last_name}")
        logger.info(f"   Username: {user.username}")
        logger.info(f"   Is bot: {user.is_bot}")
        logger.info(f"   Все атрибуты: {dir(user)}")
        
        return user, None
    except UsernameInvalid:
        return None, "Неверный формат username"
    except UsernameNotOccupied:
        return None, "Пользователь не найден"
    except FloodWait as e:
        return None, f"Превышен лимит. Подожди {e.value} сек"
    except Exception as e:
        logger.error(f"Ошибка получения пользователя: {e}")
        return None, str(e)

# --- АНАЛИЗ АККАУНТА ---
def analyze_account(user):
    if not user:
        return None
    
    # Явно проверяем is_bot
    is_bot = getattr(user, 'is_bot', False)
    
    # ОТЛАДКА: выводим значение is_bot
    logger.info(f"🔍 Анализ: is_bot = {is_bot} для {user.username}")
    
    # Статус
    status = ""
    if not is_bot and hasattr(user, 'status'):
        status_map = {
            'online': '🟢 Онлайн',
            'recently': '🟡 Недавно был',
            'within_week': '🟠 Был на этой неделе',
            'within_month': '🔶 Был в этом месяце',
            'long_ago': '🔴 Давно не появлялся'
        }
        status = f"\n*Статус:* {status_map.get(str(user.status), 'Неизвестно')}"
    
    # Дата создания
    date_created = ""
    if hasattr(user, 'date') and user.date:
        dt = datetime.fromtimestamp(user.date)
        date_created = f"\n*Аккаунт создан:* {dt.strftime('%d.%m.%Y %H:%M')}"
    
    if is_bot:
        return (
            f"🤖 *БОТ ДЕТЕКТИРОВАН*\n\n"
            f"Аккаунт является *ботом*\n\n"
            f"*ID:* `{user.id}`\n"
            f"*Имя:* {user.first_name or 'Отсутствует'}\n"
            f"*Фамилия:* {user.last_name or 'Отсутствует'}\n"
            f"*Username:* @{user.username if user.username else 'Отсутствует'}"
            f"{date_created}\n\n"
            f"📌 *Тип:* Telegram Bot"
        )
    else:
        return (
            f"✅ *ЧЕЛОВЕК ПОДТВЕРЖДЕН*\n\n"
            f"Аккаунт принадлежит *реальному пользователю*\n\n"
            f"*ID:* `{user.id}`\n"
            f"*Имя:* {user.first_name or 'Отсутствует'}\n"
            f"*Фамилия:* {user.last_name or 'Отсутствует'}\n"
            f"*Username:* @{user.username if user.username else 'Отсутствует'}"
            f"{status}"
            f"{date_created}\n\n"
            f"👤 *Тип:* Личный аккаунт"
        )

# --- ГЛАВНОЕ МЕНЮ ---
async def main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    
    is_subscribed = await check_subscription(user_id)
    
    if not is_subscribed:
        keyboard = [
            [InlineKeyboardButton("📢 Подписаться на канал", url=CHANNEL_LINK)],
            [InlineKeyboardButton("✅ Проверить подписку", callback_data="check_sub")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        text = (
            f"🔐 *ДОСТУП ЗАКРЫТ*\n\n"
            f"Чтобы использовать бота, подпишись на канал\n\n"
            f"После подписки нажми *«Проверить подписку»*"
        )
        
        if update.callback_query:
            try:
                await update.callback_query.edit_message_text(text, reply_markup=reply_markup, parse_mode='Markdown')
            except BadRequest:
                await update.callback_query.message.reply_text(text, reply_markup=reply_markup, parse_mode='Markdown')
        else:
            await update.message.reply_text(text, reply_markup=reply_markup, parse_mode='Markdown')
        return
    
    remaining = get_remaining_requests(user_id)
    
    keyboard = [
        [InlineKeyboardButton("🔍 Проверить аккаунт", callback_data="check_acc")],
        [InlineKeyboardButton("📊 Мой профиль", callback_data="profile")],
        [InlineKeyboardButton("👥 Реферальная система", callback_data="referral")],
        [InlineKeyboardButton("ℹ️ Помощь", callback_data="help")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    text = (
        f"👋 *Привет, {update.effective_user.first_name}!*\n\n"
        f"Я помогу определить — *человек* или *бот*\n\n"
        f"📊 *Доступно запросов:* {remaining}\n\n"
        f"_Отправь мне username_"
    )
    
    if update.callback_query:
        try:
            await update.callback_query.edit_message_text(text, reply_markup=reply_markup, parse_mode='Markdown')
        except BadRequest:
            await update.callback_query.message.reply_text(text, reply_markup=reply_markup, parse_mode='Markdown')
    else:
        await update.message.reply_text(text, reply_markup=reply_markup, parse_mode='Markdown')

# --- ОБРАБОТЧИК КОМАНД ---
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    first_name = update.effective_user.first_name
    
    data, user_data = get_user_data(user_id)
    if not user_data.get("first_name"):
        user_data["first_name"] = first_name
        save_data(data)
    
    if context.args and context.args[0].startswith('ref_'):
        try:
            referrer_id = int(context.args[0].split('_')[1])
            
            if referrer_id != user_id:
                if not user_data.get("referred_by"):
                    user_data["referred_by"] = referrer_id
                    save_data(data)
                    
                    add_bonus_requests(referrer_id, REFERRAL_BONUS)
                    add_referral(referrer_id, user_id)
                    
                    try:
                        await context.bot.send_message(
                            chat_id=referrer_id,
                            text=f"🎉 *Новый реферал!*\n\nПользователь @{update.effective_user.username if update.effective_user.username else 'без username'} присоединился по твоей ссылке\n\nПолучено +{REFERRAL_BONUS} бонусных запросов",
                            parse_mode='Markdown'
                        )
                    except:
                        pass
                    
                    await update.message.reply_text(
                        f"🎉 *Добро пожаловать!*\n\n"
                        f"Ты присоединился по реферальной ссылке\n\n"
                        f"Приглашай друзей и получай бонусные запросы!",
                        parse_mode='Markdown'
                    )
        except (ValueError, IndexError):
            pass
    
    await main_menu(update, context)

# --- ОБРАБОТЧИК ИНЛАЙН КНОПОК ---
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user_id = query.from_user.id
    
    if query.data == "check_sub":
        is_subscribed = await check_subscription(user_id)
        if is_subscribed:
            await main_menu(update, context)
        else:
            keyboard = [
                [InlineKeyboardButton("📢 Подписаться на канал", url=CHANNEL_LINK)],
                [InlineKeyboardButton("✅ Проверить подписку", callback_data="check_sub")]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            await query.edit_message_text(
                f"❌ *Подписка не найдена*\n\n"
                f"Ты не подписан на канал\n\n"
                f"1️⃣ Нажми *«Подписаться на канал»*\n"
                f"2️⃣ Подпишись\n"
                f"3️⃣ Нажми *«Проверить подписку»*",
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
    
    elif query.data == "check_acc":
        remaining = get_remaining_requests(user_id)
        
        if remaining <= 0:
            keyboard = [[InlineKeyboardButton("🔙 Назад", callback_data="back")]]
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            await query.edit_message_text(
                f"⚠️ *Лимит запросов исчерпан*\n\n"
                f"Использовано {DAILY_LIMIT} запросов",
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
            return
        
        text = (
            f"🔍 *Отправь username*\n\n"
            f"Форматы:\n"
            f"• `@username`\n"
            f"• `t.me/username`\n"
            f"• просто `username`\n\n"
            f"📊 *Осталось:* {remaining}"
        )
        keyboard = [[InlineKeyboardButton("🔙 Назад", callback_data="back")]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode='Markdown')
    
    elif query.data == "profile":
        data, user_data = get_user_data(user_id)
        reset_daily_requests(user_id)
        
        total = DAILY_LIMIT + user_data.get("bonus_requests", 0)
        used = user_data.get("requests", 0)
        remaining = total - used
        referrals = len(user_data.get("referrals", []))
        bonus = user_data.get("bonus_requests", 0)
        
        text = (
            f"📊 *Профиль*\n\n"
            f"👤 *Пользователь:* {query.from_user.first_name}\n"
            f"🆔 *ID:* `{user_id}`\n\n"
            f"📈 *Статистика:*\n"
            f"• Всего: {total}\n"
            f"• Использовано: {used}\n"
            f"• Осталось: {remaining}\n"
            f"• Бонусных: +{bonus}\n\n"
            f"👥 *Рефералов:* {referrals}"
        )
        keyboard = [[InlineKeyboardButton("🔙 Назад", callback_data="back")]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode='Markdown')
    
    elif query.data == "referral":
        bot_info = await context.bot.get_me()
        referral_link = f"https://t.me/{bot_info.username}?start=ref_{user_id}"
        
        data, user_data = get_user_data(user_id)
        referrals = len(user_data.get("referrals", []))
        bonus = user_data.get("bonus_requests", 0)
        
        text = (
            f"👥 *Реферальная система*\n\n"
            f"Приглашай друзей и получай *+{REFERRAL_BONUS} запросов* за каждого!\n\n"
            f"📊 *Статистика:*\n"
            f"• Приглашено: {referrals}\n"
            f"• Получено бонусов: +{bonus}\n\n"
            f"🔗 *Твоя ссылка:*\n"
            f"`{referral_link}`"
        )
        keyboard = [
            [InlineKeyboardButton("📤 Поделиться", url=f"https://t.me/share/url?url={referral_link}&text=Используй этого крутого бота для проверки аккаунтов!")],
            [InlineKeyboardButton("🔙 Назад", callback_data="back")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode='Markdown')
    
    elif query.data == "help":
        text = (
            f"ℹ️ *Помощь*\n\n"
            f"1️⃣ Отправь *username* для проверки\n"
            f"2️⃣ Получи результат\n\n"
            f"📌 *Форматы:*\n"
            f"• `@username`\n"
            f"• `t.me/username`\n"
            f"• просто `username`\n\n"
            f"📊 *Лимиты:*\n"
            f"• {DAILY_LIMIT} запросов в день\n"
            f"• +{REFERRAL_BONUS} за реферала"
        )
        keyboard = [[InlineKeyboardButton("🔙 Назад", callback_data="back")]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode='Markdown')
    
    elif query.data == "back":
        await main_menu(update, context)

# --- ОБРАБОТЧИК ТЕКСТОВЫХ СООБЩЕНИЙ ---
async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    
    is_subscribed = await check_subscription(user_id)
    if not is_subscribed:
        keyboard = [
            [InlineKeyboardButton("📢 Подписаться на канал", url=CHANNEL_LINK)],
            [InlineKeyboardButton("✅ Проверить подписку", callback_data="check_sub")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await update.message.reply_text(
            f"🔐 *Доступ запрещен*\n\nПодпишись на канал",
            reply_markup=reply_markup,
            parse_mode='Markdown'
        )
        return
    
    remaining = get_remaining_requests(user_id)
    if remaining <= 0:
        await update.message.reply_text(
            f"⚠️ *Лимит исчерпан*\n\n{DAILY_LIMIT} запросов в день",
            parse_mode='Markdown'
        )
        return
    
    text = update.message.text.strip()
    
    if '/t.me/' in text:
        username = text.split('/')[-1].split('?')[0]
    elif text.startswith('@'):
        username = text[1:]
    else:
        username = text
    
    if not re.match(r'^[a-zA-Z0-9_]{5,32}$', username):
        await update.message.reply_text(
            f"❌ *Неверный формат*\n\nТолько латиница, цифры и _\nДлина 5-32 символа",
            parse_mode='Markdown'
        )
        return
    
    status_message = await update.message.reply_text(
        f"🔍 *Проверяю...*\n\n`@{username}`",
        parse_mode='Markdown'
    )
    
    try:
        user, error = await get_user_info(username)
        
        if user:
            add_request(user_id)
            response = analyze_account(user)
            remaining_after = get_remaining_requests(user_id)
            response += f"\n\n📊 *Осталось:* {remaining_after}"
            await status_message.edit_text(response, parse_mode='Markdown')
        else:
            await status_message.edit_text(
                f"❌ *Не найден*\n\n`@{username}`\n\n{error}",
                parse_mode='Markdown'
            )
    except Exception as e:
        logger.error(f"Ошибка: {e}")
        await status_message.edit_text(
            f"❌ *Ошибка*\n\nПопробуй позже",
            parse_mode='Markdown'
        )

# --- ЗАПУСК БОТА ---
async def main():
    print("🔄 Запуск Pyrogram...")
    
    try:
        await pyro_client.start()
        logger.info("✅ Pyrogram запущен")
        print("✅ Pyrogram подключен!")
        
        me = await pyro_client.get_me()
        print(f"✅ Бот: @{me.username}")
        
        try:
            chat = await pyro_client.get_chat(CHANNEL_ID)
            print(f"✅ Канал: {chat.title}")
            print(f"✅ ID канала: {CHANNEL_ID}")
        except Exception as e:
            print(f"⚠️ Ошибка доступа к каналу: {e}")
            
    except Exception as e:
        logger.error(f"❌ Ошибка: {e}")
        print(f"\n❌ Ошибка подключения: {e}")
        return
    
    application = Application.builder().token(BOT_TOKEN).build()
    
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CallbackQueryHandler(button_handler))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    
    print("\n🚀 Бот запущен!")
    print("⚠️ Бот должен быть администратором канала")
    
    await application.initialize()
    await application.start()
    await application.updater.start_polling()
    
    try:
        while True:
            await asyncio.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        await application.updater.stop()
        await application.stop()
        await application.shutdown()
        await pyro_client.stop()
        print("\n👋 Бот остановлен")

if __name__ == "__main__":
    asyncio.run(main())

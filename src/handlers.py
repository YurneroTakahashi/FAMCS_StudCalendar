import logging
import re
from datetime import datetime, timedelta

import aiosqlite
import pytz
from aiogram import F, Router, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, ReplyKeyboardMarkup)
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

from config import ADMIN_IDS, TIMEZONE
from database import (add_reminder, add_user, get_all_users,
                      get_homework_status, get_user, get_user_settings,
                      set_homework_status, update_user_setting)
from google_sheet import (add_deadline_to_sheet, add_homework_to_sheet,
                          clear_cache, get_day_name_ru, get_deadlines,
                          get_homework, get_schedule, get_schedule_for_day,
                          is_monitor)
from utils import generate_ics_calendar

router = Router()
logger = logging.getLogger(__name__)


# --- STATES ---
class ProfileState(StatesGroup):
    waiting_for_course = State()
    waiting_for_group = State()


class ReminderState(StatesGroup):
    waiting_for_text = State()
    waiting_for_datetime = State()


class HomeworkState(StatesGroup):
    waiting_for_subject = State()
    waiting_for_task = State()
    waiting_for_date = State()


class DeadlineState(StatesGroup):
    waiting_for_name = State()
    waiting_for_description = State()
    waiting_for_date = State()


class SearchState(StatesGroup):
    waiting_for_query = State()


class SettingsState(StatesGroup):
    waiting_digest_time = State()


def get_main_menu_kb():
    builder = ReplyKeyboardBuilder()
    builder.button(text="📅 Сегодня")
    builder.button(text="📆 Неделя")
    builder.button(text="📝 Мои ДЗ")
    builder.button(text="⏳ Дедлайны")
    builder.button(text="⏰ Напомнить")
    builder.button(text="📢 Добавить (Староста)")
    builder.button(text="⚙️ Мой профиль")
    builder.button(text="⚙️ Настройки")
    builder.button(text="❓ Помощь")

    builder.adjust(1, 2, 2, 2, 2)
    return builder.as_markup(resize_keyboard=True, one_time_keyboard=False)


def get_day_navigation_kb(course, group, target_date: datetime):
    today = datetime.now(pytz.timezone(TIMEZONE)).date()
    yesterday = today - timedelta(days=1)
    tomorrow = today + timedelta(days=1)

    group_safe = group.replace(" ", "x")

    builder = InlineKeyboardBuilder()
    builder.button(
        text="⬅️ Вчера",
        callback_data=f"nav_{yesterday.strftime('%Y%m%d')}_{course}_{group_safe}",
    )
    builder.button(
        text="🔄 Сегодня",
        callback_data=f"nav_{today.strftime('%Y%m%d')}_{course}_{group_safe}",
    )
    builder.button(
        text="Завтра ➡️",
        callback_data=f"nav_{tomorrow.strftime('%Y%m%d')}_{course}_{group_safe}",
    )
    builder.adjust(3)
    return builder.as_markup()


@router.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    await delete_user_message(message)

    user = await get_user(message.from_user.id)
    if user:
        text = (
            f"👋 **Привет, {message.from_user.username or 'студент'}!**\n\n"
            f"🎓 **Твой профиль:**\n"
            f"• Курс: `{user['course']}`\n"
            f"• Группа: `{user['group_name']}`\n\n"
            f"Я готов показать расписание! Выбирай команду в меню 👇"
        )
        await message.answer(
            text, parse_mode="Markdown", reply_markup=get_main_menu_kb()
        )
    else:
        text = (
            "👋 **Привет! Я СтудКалендарь ФПМИ** 🎓\n\n"
            "Я помогу тебе не пропустить пары, дедлайны и важные события.\n\n"
            "🔧 **Давай настроим профиль:**\n"
            "Напиши номер курса (цифрой, например: `1`):"
        )
        await message.answer(text, parse_mode="Markdown")
        await state.set_state(ProfileState.waiting_for_course)


@router.message(ProfileState.waiting_for_course, F.text.isdigit())
async def process_course(message: types.Message, state: FSMContext):
    await state.update_data(course=int(message.text))
    await message.answer(
        "✅ Курс принят!\n\n"
        "Теперь напиши название группы\n"
        "(например `3 группа`):",
        parse_mode="Markdown",
    )
    await state.set_state(ProfileState.waiting_for_group)


@router.message(ProfileState.waiting_for_group)
async def process_group(message: types.Message, state: FSMContext):
    data = await state.get_data()
    await add_user(
        message.from_user.id, message.from_user.username, data['course'], message.text
    )
    text = (
        "✅ **Профиль успешно сохранён!**\n\n"
        "Теперь ты можешь:\n"
        "• Смотреть расписание на сегодня и неделю\n"
        "• Искать пары по предмету\n"
        "• Получать напоминания о дедлайнах\n\n"
        "Пользуйся меню внизу 👇"
    )
    await message.answer(text, parse_mode="Markdown", reply_markup=get_main_menu_kb())
    await state.clear()


@router.message(Command("menu"))
@router.message(F.text == "❓ Помощь")
async def cmd_help(message: types.Message):

    await delete_user_message(message)

    user = await get_user(message.from_user.id)
    text = (
        "❓ **Помощь и возможности бота**\n\n"
        "📅 **Расписание:**\n"
        "• `Сегодня` — пары на текущий день\n"
        "• `Неделя` — расписание на 7 дней\n"
        "• Кнопки `⬅️ Вчера` / `Завтра ➡️` под сообщением для навигации\n\n"
        "📝 **ДЗ и Дедлайны:**\n"
        "• `Мои ДЗ` — список домашних заданий\n"
        "• `Дедлайны` — курсовые и проекты\n\n"
        "⚙️ **Для старост:**\n"
        "• Кнопка `Добавить` доступна только пользователям из списка старост\n\n"
        "💡 **Совет:** Если расписание не обновляется, напиши `/start` чтобы проверить профиль."
    )
    await message.answer(text, parse_mode="Markdown", reply_markup=get_main_menu_kb())


@router.message(F.text == "📅 Сегодня")
async def cmd_today(message: types.Message):
    await delete_user_message(message)

    user = await get_user(message.from_user.id)
    if not user:
        return await message.answer(
            "⚠️ Сначала настрой профиль через /start", reply_markup=get_main_menu_kb()
        )

    user_course = user['course']
    user_group = user['group_name']
    today_dt = datetime.now(pytz.timezone(TIMEZONE))
    today_str = today_dt.strftime('%d-%m-%Y')
    day_name = get_day_name_ru()

    lessons = await get_schedule(user_course, user_group)
    homework = await get_homework(user_group, user_course)

    text = f"📅 **{day_name}, {today_str}**\n"
    text += f"👤 Группа: `{user_group}` | Курс: `{user_course}`\n"
    text += "━━━━━━━━━━━━━━━━━━━━━━\n\n"

    if lessons:
        text += "**📚 Пары на сегодня:**\n"
        for i, l in enumerate(lessons, 1):
            time_val = l.get('Время', '—')
            subj = l.get('Предмет', '—')
            room = l.get('Аудитория', '')
            teach = l.get('Преподаватель', '')
            type_ = l.get('Тип', '')

            icon = "🟢"
            if "Лекц" in str(type_):
                icon = "🔴"
            elif "Лаб" in str(type_):
                icon = "🔵"
            elif "Практ" in str(type_) or "Семин" in str(type_):
                icon = "🟡"

            text += f"{icon} **{i}. {time_val} — {subj}**\n"
            if room:
                text += f"   📍 Ауд: `{room}`\n"
            if teach:
                text += f"   👨‍ {teach}\n"
            text += "\n"
    else:
        text += "🎉 **Пар нет! Можно отдыхать!** 😎\n\n"

    today_obj = today_dt.date()
    soon_hw = [
        h
        for h in homework
        if h.get('Срок_obj') and h['Срок_obj'] <= today_obj + timedelta(days=2)
    ]
    if soon_hw:
        text += "━━━━━━━━━━━━━━━━━━━━━━\n"
        text += "**📝 Горящие ДЗ:**\n"
        for h in soon_hw[:3]:
            text += f"• `{h.get('Предмет')}`: до {h.get('Срок')}\n"
        text += "\n"

    kb = get_day_navigation_kb(user_course, user_group, today_dt)
    await message.answer(text, parse_mode="Markdown", reply_markup=kb)


@router.callback_query(F.data.startswith("nav_"))
async def handle_nav(callback: types.CallbackQuery):
    data = callback.data
    parts = data.split("_")

    if len(parts) < 4:
        return await callback.answer("Ошибка данных", show_alert=True)

    date_str_raw = parts[1]
    course = parts[2]
    group_safe = "_".join(parts[3:])

    try:
        target_date = datetime.strptime(date_str_raw, '%Y%m%d').date()

        day_name_en = target_date.strftime('%A')
        ru_days = {
            'Monday': 'Понедельник',
            'Tuesday': 'Вторник',
            'Wednesday': 'Среда',
            'Thursday': 'Четверг',
            'Friday': 'Пятница',
            'Saturday': 'Суббота',
            'Sunday': 'Воскресенье',
        }
        ru_day = ru_days.get(day_name_en, day_name_en)
        display_date = target_date.strftime('%d-%m-%Y')

        group = group_safe.replace("x", " ")

        lessons = await get_schedule_for_day(course, group, ru_day)

        text = f"📅 **{ru_day}, {display_date}**\n"
        text += f"👤 Группа: `{group}` | Курс: `{course}`\n"
        text += "━━━━━━━━━━━━━━━━━━━━━━\n\n"

        if lessons:
            text += "**📚 Пары:**\n"
            for i, l in enumerate(lessons, 1):
                time_val = l.get('Время', '—')
                subj = l.get('Предмет', '—')
                room = l.get('Аудитория', '')
                teach = l.get('Преподаватель', '')

                text += f"• **{time_val} — {subj}**\n"
                if room:
                    text += f"   📍 `{room}`\n"
                if teach:
                    text += f"   👨‍🏫 {teach}\n"
                text += "\n"
        else:
            if target_date.weekday() >= 5:
                text += "🎉 **Выходной!** \n"
            else:
                text += "**Пар нет в этот день.**\n"

        kb = get_day_navigation_kb(
            course, group, datetime.combine(target_date, datetime.min.time())
        )

        try:
            await callback.message.edit_text(
                text, parse_mode="Markdown", reply_markup=kb
            )
            await callback.answer()
        except TelegramBadRequest as e:
            if "message is not modified" in str(e):
                await callback.answer("Вы уже смотрите этот день 😉")
            else:
                await callback.message.answer(
                    text, parse_mode="Markdown", reply_markup=kb
                )
                await callback.answer()

    except Exception as e:
        logger.error(f"Nav error: {e}", exc_info=True)
        await callback.answer("Ошибка при загрузке дня", show_alert=True)


@router.message(F.text == "📆 Неделя")
async def cmd_week(message: types.Message):
    await delete_user_message(message)

    user = await get_user(message.from_user.id)
    if not user:
        return await message.answer("⚠️ Сначала настрой профиль через /start")

    today = datetime.now(pytz.timezone(TIMEZONE))
    week_days = [today + timedelta(days=i) for i in range(7)]

    text = "📆 **Расписание на неделю:**\n\n"
    found_any = False

    ru_days_map = {
        'Monday': 'Понедельник',
        'Tuesday': 'Вторник',
        'Wednesday': 'Среда',
        'Thursday': 'Четверг',
        'Friday': 'Пятница',
        'Saturday': 'Суббота',
        'Sunday': 'Воскресенье',
    }

    for day in week_days:
        date_str = day.strftime('%d-%m-%Y')
        day_name_en = day.strftime('%A')
        ru_day_name = ru_days_map.get(day_name_en, day_name_en)

        lessons = await get_schedule_for_day(
            user['course'], user['group_name'], ru_day_name
        )

        if lessons:
            found_any = True
            text += f"**{ru_day_name} ({date_str}):**\n"
            for l in lessons:
                time_val = l.get('Время', '—')
                subj = l.get('Предмет', '—')
                room = l.get('Аудитория', '')
                text += f"  • {time_val} — {subj}"
                if room:
                    text += f" ({room})"
                text += "\n"
            text += "\n"

    if not found_any:
        text += "😕 На эту неделю пар нет или данные не загружены.\n"

    await message.answer(text, parse_mode="Markdown")


@router.message(F.text == "🔍 Поиск пары")
async def cmd_search_start(message: types.Message, state: FSMContext):
    await delete_user_message(message)

    user = await get_user(message.from_user.id)
    await message.answer(
        "🔍 **Поиск пары**\n\n"
        "Введите название предмета (например, `Матан`) или фамилию преподавателя:",
        parse_mode="Markdown",
    )
    await state.set_state(SearchState.waiting_for_query)




@router.message(F.text == "📝 Мои ДЗ")
async def cmd_homework_smart(message: types.Message):
    await delete_user_message(message)

    user = await get_user(message.from_user.id)
    if not user:
        return await message.answer("⚠️ Сначала настрой профиль через /start")

    homework = await get_homework(user['group_name'], user['course'])
    if not homework:
        return await message.answer("✅ На эту неделю ДЗ нет.")

    today = datetime.now(pytz.timezone(TIMEZONE)).date()

    text = "📝 **Домашние задания**\n"
    text += f"👤 Группа: `{user['group_name']}`\n"
    text += "━━━━━━━━━━━━━━━━━━━━━━\n\n"

    found_count = 0

    relevant_hw = [
        h
        for h in homework
        if h.get('Срок_obj') and h['Срок_obj'] >= today - timedelta(days=1)
    ]

    if not relevant_hw:
        return await message.answer("✅ Все свежие ДЗ сделаны или их нет!")

    for h in relevant_hw[:15]:
        deadline = h.get('Срок_obj')
        days_left = (deadline - today).days
        deadline_str = h.get('Срок')

        if days_left < 0:
            icon = "⚰️"
            urgency = "ПРОСРОЧЕНО"
            color_tag = "❌"
        elif days_left == 0:
            icon = "🔴"
            urgency = "СДАТЬ СЕГОДНЯ!"
            color_tag = "🔥"
        elif days_left == 1:
            icon = "🟠"
            urgency = "Завтра"
            color_tag = "⚠️"
        else:
            icon = "🟢"
            urgency = f"Через {days_left} дн."
            color_tag = ""

        subject = h.get('Предмет', 'Без предмета')
        task = h.get('Задание', 'Нет описания')

        hw_key = f"{user['group_name']}_{subject}_{deadline_str}"

        text += f"{icon} **{subject}** ({urgency})\n"
        text += f"   📄 {task}\n"
        text += f"   ⏳ Дедлайн: `{deadline_str}`\n"
        text += "\n"
        found_count += 1

    if found_count == 0:
        text += "Нет активных заданий.\n"

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔄 Обновить список", callback_data="refresh_hw"
                )
            ]
        ]
    )

    await message.answer(text, parse_mode="Markdown", reply_markup=kb)


@router.message(F.text == "⏳ Дедлайны")
async def cmd_deadlines_smart(message: types.Message):
    await delete_user_message(message)

    user = await get_user(message.from_user.id)
    if not user:
        return await message.answer("⚠️ Сначала настрой профиль через /start")

    deadlines = await get_deadlines(user['group_name'],user['course'])
    if not deadlines:
        return await message.answer("✅ Дедлайнов нет!")

    today = datetime.now(pytz.timezone(TIMEZONE)).date()

    text = "⏳ **Дедлайны**\n"
    text += "━━━━━━━━━━━━━━━━━━━━━━\n\n"

    sorted_dl = sorted(deadlines, key=lambda x: x.get('Срок_obj', today))

    for d in sorted_dl[:10]:
        deadline = d.get('Срок_obj')
        if not deadline:
            continue

        days_left = (deadline - today).days
        deadline_str = d.get('Срок')

        if days_left < 0:
            icon = "☠️"
            status = "ПРОСРОЧЕНО"
        elif days_left <= 3:
            icon = "🚨"
            status = "ГОРИТ!"
        elif days_left <= 7:
            icon = "⏳"
            status = f"Осталось {days_left} дн."
        else:
            icon = "🗓️"
            status = f"До {deadline_str}"

        name = d.get('Название', 'Без названия')
        desc = d.get('Описание', '')
        points = d.get('Баллы', '')

        text += f"{icon} **{name}**\n"
        if desc:
            text += f"   _{desc}_\n"
        text += f"   📅 {status}\n"
        if points:
            text += f"   💎 Баллы: `{points}`\n"
        text += "\n"

    await message.answer(text, parse_mode="Markdown")


@router.callback_query(F.data == "refresh_hw")
async def callback_refresh_hw(callback: types.CallbackQuery):
    await callback.answer("Обновляю...")
    user = await get_user(callback.from_user.id)
    if user:
        homework = await get_homework(user['group_name'], user['course'])
        await callback.message.answer(
            "🔄 Список обновлен! Нажмите «Мои ДЗ» еще раз.",
            reply_markup=get_main_menu_kb(),
        )
    await callback.answer()


@router.message(F.text == "⏰ Напомнить")
async def cmd_remind_start(message: types.Message, state: FSMContext):
    await message.answer("✍️ Напиши текст напоминания:")
    await state.set_state(ReminderState.waiting_for_text)


@router.message(ReminderState.waiting_for_text)
async def remind_text(message: types.Message, state: FSMContext):
    await state.update_data(text=message.text)
    await message.answer(
        "🕒 Когда напомнить?\nФормат: DD-MM-YYYY HH:MM\nПример: 25-12-2025 14:30"
    )
    await state.set_state(ReminderState.waiting_for_datetime)


@router.message(ReminderState.waiting_for_datetime)
async def remind_time(message: types.Message, state: FSMContext):
    try:
        remind_at = datetime.strptime(message.text, '%d-%m-%Y %H:%M')
        data = await state.get_data()
        await add_reminder(message.from_user.id, data['text'], remind_at)
        await message.answer("✅ Напоминание установлено!")
        await state.clear()
    except ValueError:
        await message.answer("❌ Ошибка формата. Попробуй снова (DD-MM-YYYY HH:MM).")


@router.message(F.text == "📢 Добавить (Староста)")
async def cmd_monitor_menu(message: types.Message):
    if not is_monitor(message.from_user.id):
        return await message.answer(
            "❌ У вас нет прав старосты.\n\nОбратитесь к администратору для добавления в таблицу 'Старосты'."
        )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📝 Добавить ДЗ", callback_data="add_homework")],
            [
                InlineKeyboardButton(
                    text="⏳ Добавить Дедлайн", callback_data="add_deadline"
                )
            ],
        ]
    )
    await message.answer("📌 Что добавляем?", reply_markup=kb)


@router.callback_query(F.data == "add_homework")
async def add_homework_start(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.answer("📚 Введите предмет:")
    await state.set_state(HomeworkState.waiting_for_subject)
    await callback.answer()


@router.message(HomeworkState.waiting_for_subject)
async def homework_subject(message: types.Message, state: FSMContext):
    await state.update_data(subject=message.text)
    await message.answer("📝 Введите задание:")
    await state.set_state(HomeworkState.waiting_for_task)


@router.message(HomeworkState.waiting_for_task)
async def homework_task(message: types.Message, state: FSMContext):
    await state.update_data(task=message.text)
    await message.answer("📅 Введите срок (DD-MM-YYYY):\nПример: 25-12-2025")
    await state.set_state(HomeworkState.waiting_for_date)


@router.message(HomeworkState.waiting_for_date)
async def homework_date(message: types.Message, state: FSMContext):
    user = await get_user(message.from_user.id)
    if not user:
        return await message.answer("⚠️ Сначала настрой профиль через /start")
    try:
        course_to_save = user['course'] 
        datetime.strptime(message.text, '%d-%m-%Y')
        data = await state.get_data()
        if add_homework_to_sheet(
            user['group_name'], course_to_save, data['subject'], data['task'], message.text
        ):
            await message.answer("✅ ДЗ добавлено в таблицу!")
            clear_cache()
        else:
            await message.answer("❌ Ошибка записи в таблицу.")
        await state.clear()
    except ValueError:
        await message.answer("❌ Неверный формат даты (DD-MM-YYYY).")


@router.callback_query(F.data == "add_deadline")
async def add_deadline_start(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.answer("📌 Введите название (например, Курсовая по БД):")
    await state.set_state(DeadlineState.waiting_for_name)
    await callback.answer()


@router.message(DeadlineState.waiting_for_name)
async def deadline_name(message: types.Message, state: FSMContext):
    await state.update_data(name=message.text)
    await message.answer("📝 Введите описание:")
    await state.set_state(DeadlineState.waiting_for_description)


@router.message(DeadlineState.waiting_for_description)
async def deadline_description(message: types.Message, state: FSMContext):
    await state.update_data(description=message.text)
    await message.answer("📅 Введите срок (DD-MM-YYYY):\nПример: 25-12-2025")
    await state.set_state(DeadlineState.waiting_for_date)


@router.message(DeadlineState.waiting_for_date)
async def deadline_date(message: types.Message, state: FSMContext):
    user = await get_user(message.from_user.id)
    if not user:
        return await message.answer("⚠️ Сначала настрой профиль через /start")

    try:
        datetime.strptime(message.text, '%d-%m-%Y')
        data = await state.get_data()
        course_to_save = user['course']

        if add_deadline_to_sheet(
            user['group_name'], 
            course_to_save,
            data['name'], 
            data['description'], 
            message.text
        ):
            await message.answer("✅ Дедлайн добавлен в таблицу!", reply_markup=get_main_menu_kb())
            clear_cache()
        else:
            await message.answer("❌ Ошибка записи в таблицу.")
        
        await state.clear()
    except ValueError:
        await message.answer("❌ Неверный формат даты (ДД-ММ-ГГГГ).")


@router.message(Command("clear_cache"))
async def cmd_clear_cache(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    clear_cache()
    await message.answer("✅ Кэш очищен. Следующий запрос обновит данные из таблицы.")


async def delete_user_message(message: types.Message, delay: float = 0.5):

    try:
        await asyncio.sleep(delay)
        await message.delete()
    except Exception:
        pass


@router.message(F.text == "⚙️ Мой профиль")
async def cmd_profile(message: types.Message):
    await delete_user_message(message)

    user = await get_user(message.from_user.id)
    if not user:
        return await message.answer(
            "⚠️ Профиль не найден. Напиши /start", reply_markup=get_main_menu_kb()
        )

    text = (
        f"👤 **Твой профиль**\n\n"
        f"• Курс: `{user['course']}`\n"
        f"• Группа: `{user['group_name']}`\n"
        f"• ID: `{user['user_id']}`\n\n"
        f"Хочешь изменить данные?"
    )

    today_pairs = len(await get_schedule(user['course'], user['group_name']))
    homework_count = len(await get_homework(user['group_name'], user['course']))
    deadlines_count = len(await get_deadlines(user['group_name']))

    text += f"\n📊 **Статистика:**\n"
    text += f"• Пар сегодня: `{today_pairs}`\n"
    text += f"• Активных ДЗ: `{homework_count}`\n"
    text += f"• Дедлайнов: `{deadlines_count}`\n"

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔄 Сменить группу", callback_data="change_group"
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Удалить профиль", callback_data="delete_profile"
                )
            ],
        ]
    )

    await message.answer(text, parse_mode="Markdown", reply_markup=kb)


@router.callback_query(F.data == "change_group")
@router.callback_query(F.data == "change_group")
async def callback_change_group(callback: types.CallbackQuery, state: FSMContext):
    user = await get_user(callback.from_user.id)
    if user:
        await state.update_data(course=user['course'])

    await callback.message.answer(
        "🔄 Введи новую группу (например, `3 группа`):", parse_mode="Markdown"
    )
    await state.set_state(ProfileState.waiting_for_group)
    await callback.answer()


@router.callback_query(F.data == "delete_profile")
async def callback_delete_profile(callback: types.CallbackQuery):
    async with aiosqlite.connect("studcalendar.db") as db:
        await db.execute(
            "DELETE FROM users WHERE user_id = ?", (callback.from_user.id,)
        )
        await db.commit()
    await callback.message.answer(
        "❌ Профиль удалён. Напиши /start для регистрации.",
        reply_markup=get_main_menu_kb(),
    )
    await callback.answer()


@router.message(Command("settings"))
@router.message(F.text == "⚙️ Настройки")
async def cmd_settings(message: types.Message):
    user = await get_user(message.from_user.id)
    if not user:
        logger.warning(f"⚠️ User {message.from_user.id} not found in DB")
        return await message.answer(
            "⚠️ Сначала настрой профиль через /start", reply_markup=get_main_menu_kb()
        )

    settings = await get_user_settings(message.from_user.id)

    if not settings:
        logger.error(
            f"Не удалось получить настройки для user_id={message.from_user.id}"
        )
        return await message.answer("⚠️ Ошибка загрузки настроек. Попробуйте позже.")

    notif_status = (
        "✅ Включены" if settings['notifications_enabled'] else "❌ Выключены"
    )
    digest_time = settings['digest_time']

    text = (
        f"⚙️ **Настройки уведомлений**\n\n"
        f"🔔 **Все уведомления:** {notif_status}\n"
        f"⏰ **Утренний дайджест:** {digest_time}\n"
        f"Выберите действие:"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔔 Вкл/Выкл все", callback_data="set_toggle_all"
                )
            ],
            [
                InlineKeyboardButton(
                    text="⏰ Изменить время дайджеста", callback_data="set_digest_time"
                )
            ],
            [
                InlineKeyboardButton(
                    text="📥 Экспорт в Календарь", callback_data="export_calendar"
                )
            ],
        ]
    )

    await message.answer(text, parse_mode="Markdown", reply_markup=kb)




@router.callback_query(F.data == "set_toggle_all")
async def cb_toggle_all(callback: types.CallbackQuery):
    settings = await get_user_settings(callback.from_user.id)
    new_val = 0 if settings['notifications_enabled'] else 1
    await update_user_setting(callback.from_user.id, 'notifications_enabled', new_val)
    status = "включены" if new_val else "выключены"

    await callback.answer(f"Уведомления {status}")
    await edit_settings_message(callback.message, callback.from_user.id)


@router.callback_query(F.data == "set_digest_time")
async def cb_digest_time(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.answer(
        "🕒 Введите новое время для дайджеста (формат ЧЧ:ММ, например 07:30):"
    )
    await state.set_state(SettingsState.waiting_digest_time)
    await callback.answer()


@router.callback_query(F.data == "export_calendar")
async def cb_export_calendar(callback: types.CallbackQuery):
    await callback.answer("⏳ Генерирую календарь...")

    user = await get_user(callback.from_user.id)
    if not user:
        return await callback.message.answer("⚠️ Профиль не найден")

    all_lessons = []
    user_group_clean = str(user['group_name']).lower().strip()
    user_course = str(user['course']).strip()

    import re

    from google_sheet import DATA_STORE

    for key, lessons in DATA_STORE["schedule"].items():
        parts = key.split("_")
        if len(parts) < 3:
            continue

        k_course = parts[0]
        k_day = parts[-1]
        k_group = "_".join(parts[1:-1]).lower().strip()

        if k_course == user_course:
            if k_group == user_group_clean:
                for l in lessons:
                    l_copy = l.copy()
                    l_copy['День'] = k_day
                    all_lessons.append(l_copy)
            else:
                u_digits = re.findall(r'\d+', user_group_clean)
                k_digits = re.findall(r'\d+', k_group)
                if u_digits and k_digits and u_digits[0] == k_digits[0]:
                    for l in lessons:
                        l_copy = l.copy()
                        l_copy['День'] = k_day
                        all_lessons.append(l_copy)

    if not all_lessons:
        return await callback.message.answer(
            "😕 Расписание пусто, нечего экспортировать."
        )

    from utils import generate_ics_calendar

    ics_data = await generate_ics_calendar(
        all_lessons, user['group_name'], user['course']
    )

    from io import BytesIO

    file_buffer = BytesIO(ics_data)
    file_buffer.name = f"schedule_{user['group_name']}.ics"

    await callback.message.answer_document(
        document=types.BufferedInputFile(file_buffer.read(), filename=file_buffer.name),
        caption=f"📅 **Ваше расписание**\n\nОткройте этот файл, чтобы добавить все пары в Google Calendar, Apple Calendar или Outlook.\nДействует на 2 месяца вперед.",
        parse_mode="Markdown",
    )


async def edit_settings_message(message, user_id):
    """Обновляет сообщение с настройками (для callback)"""
    user = await get_user(user_id)
    if not user:
        return await message.answer(
            "⚠️ Сначала настрой профиль через /start", reply_markup=get_main_menu_kb()
        )

    settings = await get_user_settings(user_id)
    if not settings:
        return await message.answer("⚠️ Ошибка загрузки настроек.")

    notif_status = (
        "✅ Включены" if settings['notifications_enabled'] else "❌ Выключены"
    )
    digest_time = settings['digest_time']

    text = (
        f"⚙️ **Настройки уведомлений**\n\n"
        f"🔔 **Все уведомления:** {notif_status}\n"
        f"⏰ **Утренний дайджест:** {digest_time}\n"
        f"Выберите действие:"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔔 Вкл/Выкл все", callback_data="set_toggle_all"
                )
            ],
            [
                InlineKeyboardButton(
                    text="⏰ Изменить время дайджеста", callback_data="set_digest_time"
                )
            ],
            [
                InlineKeyboardButton(
                    text="📥 Экспорт в Календарь", callback_data="export_calendar"
                )
            ],
        ]
    )

    try:
        await message.edit_text(text, parse_mode="Markdown", reply_markup=kb)
    except Exception as e:
        logger.warning(f"Could not edit message: {e}")
        await message.answer(text, parse_mode="Markdown", reply_markup=kb)


@router.message(Command("settings"))
@router.message(F.text == "⚙️ Настройки")
async def cmd_settings(message: types.Message):
    logger.info(f"🔧 /settings called by user {message.from_user.id}")
    await edit_settings_message(message, message.from_user.id)


@router.message(SettingsState.waiting_digest_time)
async def process_digest_time(message: types.Message, state: FSMContext):
    time_text = message.text.strip()

    if (
        len(time_text) == 5
        and time_text[2] == ':'
        and time_text.replace(':', '').isdigit()
    ):
        success = await update_user_setting(
            message.from_user.id, 'digest_time', time_text
        )
        if success:
            await message.answer(
                f"✅ Время дайджеста изменено на {time_text}",
                reply_markup=get_main_menu_kb(),
            )
            await state.clear()
        else:
            await message.answer("❌ Ошибка сохранения. Попробуйте снова.")
            await state.clear()
    else:
        await message.answer(
            "❌ Неверный формат. Пожалуйста, введите время как ЧЧ:ММ (например, 08:30)."
        )

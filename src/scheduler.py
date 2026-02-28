import asyncio
from datetime import datetime

import pytz
from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from config import BOT_TOKEN, MAILING_DELAY, TIMEZONE
from database import get_all_users, get_pending_reminders, mark_reminder_sent
from google_sheet import get_deadlines, get_homework, get_schedule

bot = Bot(token=BOT_TOKEN)
scheduler = AsyncIOScheduler(timezone=pytz.timezone(TIMEZONE))


async def send_daily_digest():
    users = await get_all_users()
    today_str = datetime.now(pytz.timezone(TIMEZONE)).strftime('%d-%m-%Y')
    today_obj = datetime.now(pytz.timezone(TIMEZONE)).date()

    count = 0
    for user in users:
        try:
            lessons = await get_schedule(user['group_name'], today_str)
            homework = await get_homework(user['group_name'])
            deadlines = await get_deadlines(user['group_name'])

            text = f"📅 **Добрый день! {today_str}**\n\n"

            if lessons:
                text += "**📚 Пары:**\n"
                for l in lessons:
                    text += f"• {l.get('Время')} — {l.get('Предмет')} ({l.get('Аудитория')})\n"
            else:
                text += "🎉 **Пар нет!**\n"

            soon_hw = [
                h
                for h in homework
                if h.get('Срок_obj')
                and h['Срок_obj'] <= today_obj.replace(day=min(today_obj.day + 2, 28))
            ]
            if soon_hw:
                text += "\n**📝 ДЗ:**\n"
                for h in soon_hw[:3]:
                    text += f"• {h.get('Предмет')}: до {h.get('Срок')}\n"

            soon_dl = [
                d
                for d in deadlines
                if d.get('Срок_obj')
                and d['Срок_obj'] <= today_obj.replace(day=min(today_obj.day + 7, 28))
            ]
            if soon_dl:
                text += "\n**⏳ Дедлайны:**\n"
                for d in soon_dl[:3]:
                    text += f"• {d.get('Название')}: до {d.get('Срок')}\n"

            await bot.send_message(user['user_id'], text, parse_mode="Markdown")
            count += 1

            await asyncio.sleep(MAILING_DELAY)
        except Exception as e:
            print(f"Failed to send to {user['user_id']}: {e}")

    print(f"Digest sent to {count} users.")


async def check_reminders():
    reminders = await get_pending_reminders()
    for rem in reminders:
        try:
            await bot.send_message(
                rem['user_id'],
                f"⏰ **Напоминание:**\n{rem['text']}",
                parse_mode="Markdown",
            )
            await mark_reminder_sent(rem['id'])
        except Exception as e:
            print(f"Reminder error: {e}")


async def send_evening_reminder():
    users = await get_all_users()
    tomorrow = datetime.now(pytz.timezone(TIMEZONE))
    from datetime import timedelta

    tomorrow = tomorrow + timedelta(days=1)
    tomorrow_str = tomorrow.strftime('%d-%m-%Y')

    count = 0
    for user in users:
        try:
            lessons = get_schedule(user['group_name'], tomorrow_str)

            if lessons:
                text = f"🌙 **Вечерний дайджест**\n\n"
                text += f"**Завтра, {tomorrow_str}:**\n"
                for l in lessons:
                    text += f"• {l.get('Время')} — {l.get('Предмет')} ({l.get('Аудитория')})\n"

                await bot.send_message(user['user_id'], text, parse_mode="Markdown")
                count += 1
                await asyncio.sleep(MAILING_DELAY)
        except Exception as e:
            print(f"Evening reminder error: {e}")

    print(f"Evening digest sent to {count} users.")


async def send_daily_digest():
    users = await get_all_users()
    now = datetime.now(pytz.timezone(TIMEZONE))
    today_str = now.strftime('%d-%m-%Y')
    day_name = get_day_name_ru()

    for user in users:
        settings = await get_user_settings(user['user_id'])

        if not settings['notifications_enabled']:
            continue

        current_time_str = now.strftime('%H:%M')
        if current_time_str != settings['digest_time']:
            continue

        lessons = await get_schedule(user['course'], user['group_name'])

        try:
            await bot.send_message(user['user_id'], text, parse_mode="Markdown")
        except Exception:
            pass



def start_scheduler():
    scheduler.add_job(send_daily_digest, CronTrigger(hour=8, minute=0))
    scheduler.add_job(send_evening_reminder, CronTrigger(hour=20, minute=0))
    scheduler.add_job(check_reminders, CronTrigger(minute='*'))
    scheduler.start()

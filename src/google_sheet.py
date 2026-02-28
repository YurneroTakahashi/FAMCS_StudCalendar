import asyncio
import logging
import re
import threading
from datetime import datetime, timedelta

import gspread
import pytz
from google.oauth2.service_account import Credentials

from config import GOOGLE_SHEET_ID, TIMEZONE

logger = logging.getLogger(__name__)

SCOPE = ["https://www.googleapis.com/auth/spreadsheets"]
CREDS_FILE = "credentials.json"


class DataCache:
    def __init__(self, ttl_seconds=300):
        self.ttl = ttl_seconds
        self.data = {}
        self.timestamps = {}

    def get(self, key):
        if key in self.data:
            if datetime.now() - self.timestamps[key] < timedelta(seconds=self.ttl):
                return self.data[key]
            else:
                del self.data[key]
                del self.timestamps[key]
        return None

    def set(self, key, value):
        self.data[key] = value
        self.timestamps[key] = datetime.now()

    def clear(self):
        self.data.clear()
        self.timestamps.clear()


cache = DataCache(300)

DATA_STORE = {
    "schedule": {},
    "homework": {},
    "deadlines": {},
    "monitors": [],
    "last_update": None,
}

LOCK = threading.Lock()
_client = None


def get_client():
    global _client
    if _client is None:
        try:
            creds = Credentials.from_service_account_file(CREDS_FILE, scopes=SCOPE)
            _client = gspread.authorize(creds)
            logger.info(" Google Client initialized")
        except Exception as e:
            logger.error(f"Ошибка Google Auth {e}")
    return _client


def get_day_name_ru():
    days = {
        0: "Понедельник",
        1: "Вторник",
        2: "Среда",
        3: "Четверг",
        4: "Пятница",
        5: "Суббота",
        6: "Воскресенье",
    }
    today = datetime.now(pytz.timezone(TIMEZONE))
    return days[today.weekday()]


def fetch_all_data():
    logger.info("Начинаем получать данные из Таблицы")
    start_time = datetime.now()

    try:
        client = get_client()
        if not client:
            return

        spreadsheet = client.open_by_key(GOOGLE_SHEET_ID)

        try:
            sheet_sched = spreadsheet.worksheet("DB_Расписание")
            records = sheet_sched.get_all_records()

            temp_schedule = {}

            for row in records:
                course = str(row.get('Курс', '')).strip()
                group = str(row.get('Группа', '')).strip()
                day = str(
                    row.get('День', '')
                ).strip()  

                if not course or not group or not day:
                    continue

                key = f"{course}_{group}_{day}"

                if key not in temp_schedule:
                    temp_schedule[key] = []

                temp_schedule[key].append(
                    {
                        "Время": row.get('Время', ''),
                        "Предмет": row.get('Предмет', ''),
                        "Тип": row.get('Тип', ''),
                        "Преподаватель": row.get('Преподаватель', ''),
                        "Аудитория": row.get('Аудитория', ''),
                    }
                )

            for key in temp_schedule:
                temp_schedule[key].sort(key=lambda x: str(x.get('Время', '00:00')))

            with LOCK:
                DATA_STORE["schedule"] = temp_schedule
            logger.info(
                f"Расписание загружено: {len(temp_schedule)}"
            )

        except gspread.WorksheetNotFound:
            logger.error(" Лист 'DB_Расписание' не найден")


        try:
            sheet_hw = spreadsheet.worksheet("ДЗ")
            records_hw = sheet_hw.get_all_records()
            temp_homework = {}
            today = datetime.now(pytz.timezone(TIMEZONE)).date()

            for row in records_hw:
                group = str(row.get('Группа', '')).strip()
                if group:
                    deadline_str = str(row.get('Срок', ''))
                    if group not in temp_homework:
                        temp_homework[group] = []
                    temp_homework[group].append(row)

            with LOCK:
                DATA_STORE["homework"] = temp_homework
        except Exception as e:
            logger.warning(f"Ошибка загрузки ДЗ: {e}")

        try:
            sheet_dl = spreadsheet.worksheet("Дедлайны")
            records_dl = sheet_dl.get_all_records()
            temp_deadlines = {}
            for row in records_dl:
                group = str(row.get('Группа', '')).strip()
                if group:
                    if group not in temp_deadlines:
                        temp_deadlines[group] = []
                    temp_deadlines[group].append(row)

            with LOCK:
                DATA_STORE["deadlines"] = temp_deadlines
        except Exception as e:
            logger.warning(f"⚠️ Ошибка загрузки Дедлайнов: {e}")

        try:
            sheet_mon = spreadsheet.worksheet("Старосты")
            monitors_col = sheet_mon.col_values(1)
            temp_monitors = [str(x).strip() for x in monitors_col if str(x).strip()]
            with LOCK:
                DATA_STORE["monitors"] = temp_monitors
        except Exception as e:
            logger.warning(f" Ошибка загрузки старост: {e}")

        DATA_STORE["last_update"] = datetime.now()
        elapsed = (datetime.now() - start_time).total_seconds()
        logger.info(f"Данные получены за {elapsed:.2f}s")

    except Exception as e:
        logger.error(f" Крит ошибка при ловле  {e}", exc_info=True)


async def background_refresher(interval_seconds=300):
    while True:
        await asyncio.sleep(interval_seconds)
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, fetch_all_data)


def start_refresher():
    fetch_all_data()
    asyncio.create_task(background_refresher())



async def get_schedule(course, group_name):
    day_name = get_day_name_ru()  # "Среда"

    user_course = str(course).strip()
    user_group_raw = str(group_name).strip()
    user_group_clean = user_group_raw.lower()

    logger.info(
        f" ПОИСК: Курс='{user_course}', Группа='{user_group_raw}', День='{day_name}'"
    )

    target_key = None
    found_keys_sample = []

    with LOCK:
        all_keys = list(DATA_STORE["schedule"].keys())

        relevant_keys = [
            k
            for k in all_keys
            if k.startswith(f"{user_course}_") and k.endswith(f"_{day_name}")
        ]

        if not relevant_keys:
            return []



        for key in relevant_keys:
            parts = key.split("_")
            if len(parts) < 3:
                continue

            cache_course = parts[0]
            cache_day = parts[-1]
            cache_group_raw = "_".join(parts[1:-1])
            cache_group_clean = cache_group_raw.lower().strip()

            if cache_group_clean == user_group_clean:
                target_key = key
                break

            u_digits = re.findall(r'\d+', user_group_clean)
            c_digits = re.findall(r'\d+', cache_group_clean)

            if u_digits and c_digits and u_digits[0] == c_digits[0]:
                if (
                    user_group_clean in cache_group_clean
                    or cache_group_clean in user_group_clean
                ):
                    target_key = key
                    break

        if target_key:
            lessons = DATA_STORE["schedule"].get(target_key, [])

            # Сортировка
            def parse_time(t):
                try:
                    s = str(t).split('-')[0].strip()
                    if '.' in s:
                        h, m = map(int, s.split('.'))
                    elif ':' in s:
                        h, m = map(int, s.split(':'))
                    else:
                        return 999
                    return h * 60 + m
                except:
                    return 999

            return sorted(lessons, key=lambda x: parse_time(x.get('Время', '')))
        else:
            logger.error(f" НЕ НАЙДЕНО!")
            logger.error(
                f"   Искали группу: '{user_group_raw}' (clean: '{user_group_clean}')"
            )
            logger.error(f"   Доступные варианты в кэше для этого курса/дня:")
            for k in relevant_keys:
                g = "_".join(k.split("_")[1:-1])
                logger.error(f"      -> '{g}' (clean: '{g.lower().strip()}')")

            return []



async def get_homework(group_name, course=None): 
    cache_key = f"homework_{course}_{group_name}" 
    cached = cache.get(cache_key)
    if cached:
        return cached

    loop = asyncio.get_event_loop()

    def fetch():
        try:
            client = get_client()
            if not client: return []
            sheet = client.open_by_key(GOOGLE_SHEET_ID).worksheet("ДЗ")
            records = sheet.get_all_records()
            return records
        except Exception as e:
            logger.error(f"Sheet Error (ДЗ): {e}", exc_info=True)
            return []

    records = await loop.run_in_executor(None, fetch)
    
    homework = []
    today = datetime.now(pytz.timezone(TIMEZONE)).date()

    for i, row in enumerate(records):
        row_group = str(row.get('Группа', '')).strip()
        row_course = str(row.get('Курс', '')).strip() 
        
        deadline_str = str(row.get('Срок', '')).strip()
        group_match = (row_group == str(group_name))
        course_match = (course is None) or (row_course == str(course))

        if group_match and course_match:
            deadline = parse_date_ru(deadline_str)
            if deadline and deadline >= today:
                row['Срок_obj'] = deadline
                homework.append(row)
    
    result = sorted(homework, key=lambda x: x.get('Срок_obj', today))
    cache.set(cache_key, result)
    return result



async def get_deadlines(group_name, course=None): 
    cache_key = f"deadlines_{course}_{group_name}" 
    cached = cache.get(cache_key)
    if cached:
        return cached

    loop = asyncio.get_event_loop()

    def fetch():
        try:
            client = get_client()
            if not client: return []
            sheet = client.open_by_key(GOOGLE_SHEET_ID).worksheet("Дедлайны")
            records = sheet.get_all_records()
            if len(records) > 0 and 'Курс' not in records[0]:
                 logger.warning("⚠️ В таблице 'Дедлайны' нет колонки 'Курс'! Проверь заголовки.")
            
            return records
        except Exception as e:
            logger.error(f"Sheet Error (Дедлайны): {e}", exc_info=True)
            return []

    records = await loop.run_in_executor(None, fetch)
    
    deadlines = []
    today = datetime.now(pytz.timezone(TIMEZONE)).date()

    for row in records:
        row_group = str(row.get('Группа', '')).strip()
        row_course = str(row.get('Курс', '')).strip() 
        
        deadline_str = str(row.get('Срок', '')).strip()

        group_match = (row_group == str(group_name))
        course_match = (course is None) or (row_course == str(course))

        if group_match and course_match:
            deadline = parse_date_ru(deadline_str)
            if deadline:
                if deadline >= today:
                    row['Срок_obj'] = deadline
                    deadlines.append(row)
                else:
                    logger.debug(f"⏳ Пропущен просроченный дедлайн: {row.get('Название')}")
            else:
                logger.warning(f"⚠️ Не удалось распарсить дату '{deadline_str}' для дедлайна {row.get('Название')}")
    
    result = sorted(deadlines, key=lambda x: x.get('Срок_obj', today))
    logger.info(f"✅ Найдено {len(result)} актуальных дедлайнов для группы {group_name} (Курс {course})")
    
    cache.set(cache_key, result)
    return result


def is_monitor(user_id):
    with LOCK:
        return str(user_id) in DATA_STORE["monitors"]


def add_homework_to_sheet(group, course, subject, task, deadline):
    try:
        client = get_client()
        sheet = client.open_by_key(GOOGLE_SHEET_ID).worksheet("ДЗ")
        sheet.append_row([group, course, subject, task, deadline])

        logger.info("🔄 Обновляем кэш ДЗ после записи...")
        fetch_all_data()

        return True
    except Exception as e:
        logger.error(f"Add ДЗ Error: {e}", exc_info=True)
        return False


def add_deadline_to_sheet(group, course, name, description, deadline):
    try:
        client = get_client()
        sheet = client.open_by_key(GOOGLE_SHEET_ID).worksheet("Дедлайны")
        
        row_data = [group, course, name, description, deadline]
        
        sheet.append_row(row_data)
        
        logger.info("🔄 Обновляем кэш Дедлайнов после записи...")
        fetch_all_data()
        
        return True
    except Exception as e:
        logger.error(f"Add Дедлайн Error: {e}", exc_info=True)
        return False


def clear_cache():
    logger.info("🔄 Manual cache refresh triggered")
    fetch_all_data()


async def get_schedule_for_day(course, group_name, target_day_name):
    user_course = str(course).strip()
    user_group_raw = str(group_name).strip()
    user_group_clean = user_group_raw.lower()

    target_key = None

    with LOCK:
        all_keys = list(DATA_STORE["schedule"].keys())

        for key in all_keys:
            parts = key.split("_")
            if len(parts) < 3:
                continue

            cache_course = parts[0]
            cache_day = parts[-1]
            cache_group_raw = "_".join(parts[1:-1])
            cache_group_clean = cache_group_raw.lower().strip()

            if str(cache_course) != user_course:
                continue
            if cache_day != target_day_name:
                continue

            if cache_group_clean == user_group_clean:
                target_key = key
                break

            u_digits = re.findall(r'\d+', user_group_clean)
            c_digits = re.findall(r'\d+', cache_group_clean)
            if u_digits and c_digits and u_digits[0] == c_digits[0]:
                if (
                    user_group_clean in cache_group_clean
                    or cache_group_clean in user_group_clean
                ):
                    target_key = key
                    break

        if target_key:
            lessons = DATA_STORE["schedule"].get(target_key, [])

            def parse_time(t):
                try:
                    s = str(t).split('-')[0].strip()
                    if '.' in s:
                        h, m = map(int, s.split('.'))
                    elif ':' in s:
                        h, m = map(int, s.split(':'))
                    else:
                        return 999
                    return h * 60 + m
                except:
                    return 999

            return sorted(lessons, key=lambda x: parse_time(x.get('Время', '')))
        else:
            return []


def parse_date_ru(date_str):
    if not date_str:
        return None
    try:
        return datetime.strptime(str(date_str).strip(), '%d-%m-%Y').date()
    except ValueError:
        try:
            return datetime.strptime(str(date_str).strip(), '%d.%m.%Y').date()
        except ValueError:
            return None

from datetime import datetime, timedelta

import pytz
from icalendar import Calendar, Event, vText

from config import TIMEZONE


async def generate_ics_calendar(lessons, group_name, course):
    cal = Calendar()
    cal.add('prodid', f'-//StudCalendar//{group_name}//RU')
    cal.add('version', '2.0')
    cal.add('x-wr-calname', f'Расписание {group_name} ({course} курс)')
    cal.add('x-wr-timezone', TIMEZONE)

    tz = pytz.timezone(TIMEZONE)

    today = datetime.now(tz)
    start_semester = (today - timedelta(days=30)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    end_semester = (today + timedelta(days=90)).replace(
        hour=23, minute=59, second=59, microsecond=0
    )

    days_map_ru_to_en = {
        'Понедельник': 0,
        'Вторник': 1,
        'Среда': 2,
        'Четверг': 3,
        'Пятница': 4,
        'Суббота': 5,
        'Воскресенье': 6,
    }

    processed_events = set()

    for lesson in lessons:
        day_name = lesson.get('День')
        time_str = lesson.get('Время')

        if not day_name or not time_str or day_name not in days_map_ru_to_en:
            continue

        weekday = days_map_ru_to_en[day_name]

        try:
            time_range = time_str.replace('.', ':').replace(' ', '')
            if '-' in time_range:
                start_time_str, end_time_str = time_range.split('-')
            else:
                continue

            h_start, m_start = map(int, start_time_str.split(':'))
            h_end, m_end = map(int, end_time_str.split(':'))
        except Exception as e:
            continue


        current_date = start_semester

        while current_date <= end_semester:
            if current_date.weekday() == weekday:
                start_dt = current_date.replace(
                    hour=h_start, minute=m_start, second=0, microsecond=0
                ).replace(tzinfo=None)
                end_dt = current_date.replace(
                    hour=h_end, minute=m_end, second=0, microsecond=0
                ).replace(tzinfo=None)

                subject_clean = lesson.get('Предмет', 'NoName').replace(' ', '_')
                uid = f"{subject_clean}-{group_name}-{current_date.strftime('%Y%m%d')}@studcalendar.bot"

                if uid in processed_events:
                    current_date += timedelta(days=7)
                    continue
                processed_events.add(uid)

                event = Event()
                event.add(
                    'summary', f"{lesson.get('Предмет')} ({lesson.get('Тип', '')})"
                )
                event.add('dtstart', start_dt)
                event.add('dtend', end_dt)
                event.add('dtstamp', datetime.now(tz).replace(tzinfo=None))
                event.add('uid', uid)
                event.add('X-WR-TIMEZONE', TIMEZONE)

                location_parts = []
                if lesson.get('Аудитория'):
                    location_parts.append(f"Ауд. {lesson.get('Аудитория')}")
                if lesson.get('Преподаватель'):
                    location_parts.append(
                        f"Преподаватель: {lesson.get('Преподаватель')}"
                    )

                if location_parts:
                    event.add('location', vText(" | ".join(location_parts)))

                event.add('description', vText(f"Группа: {group_name}\nКурс: {course}"))

                cal.add_component(event)

            current_date += timedelta(days=7)

    return cal.to_ical()

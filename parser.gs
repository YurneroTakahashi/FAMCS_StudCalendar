//я навайбкодил эту ***** и не стыжусь этого

// ================= НАСТРОЙКИ =================
const COURSE_NUMBER = "1"; // МЕНЯТЬ ПЕРЕД ЗАПУСКОМ: "1", "2", "3", "4"

const SOURCE_SHEET_NAME = "Расписание_Оригинал"; 
const TARGET_SHEET_NAME = "DB_Расписание";       

// === ФИКСИРОВАННЫЕ ПОТОКИ (Группы -> ID потока) ===
// Ключи должны ТОЧНО совпадать с заголовками в таблице (регистр важен!)
const STREAMS = {
  "1 группа": 1, "2 группа": 1, "3 группа": 1, "4 группа": 1,
  "5 группа": 2, "6 группа": 2, "7 группа": 2,
  "8 группа": 3, "9 группа": 3,
  "10 группа": 4, "11 группа": 4, "12 группа": 4, "13 группа": 4, "14 группа (иностр. ст.)": 4
};

// Словарь аббревиатур (дополняй по мере необходимости)
const SUBJECT_DICT = {
  "МА": "Математический анализ",
  "ЛА": "Линейная алгебра",
  "Инф": "Информатика",
  "МОП": "Машинно-ориентированное программирование",
  "РК-ПП": "Разработка кросс-платформенных приложений",
  "Англ.яз": "Английский язык",
  "Физкультура": "Физическая культура",
};

const DAYS_MAP = {
  "понедельник": "Понедельник", "пн": "Понедельник", "пон": "Понедельник",
  "вторник": "Вторник", "вт": "Вторник", "втор": "Вторник",
  "среда": "Среда", "ср": "Среда", "сред": "Среда",
  "четверг": "Четверг", "чт": "Четверг", "четв": "Четверг",
  "пятница": "Пятница", "пт": "Пятница", "пят": "Пятница",
  "суббота": "Суббота", "сб": "Суббота", "суб": "Суббота",
};

function parseSchedule() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sourceSheet = ss.getSheetByName(SOURCE_SHEET_NAME);
  const targetSheet = ss.getSheetByName(TARGET_SHEET_NAME);

  if (!sourceSheet || !targetSheet) {
    Logger.log(`❌ Ошибка: Листы '${SOURCE_SHEET_NAME}' или '${TARGET_SHEET_NAME}' не найдены.`);
    return;
  }

  // Очищаем целевой лист (оставляем заголовок)
  const lastRow = targetSheet.getLastRow();
  if (lastRow > 1) {
    // Очищаем от строки 2 до конца
    targetSheet.getRange(3, 1, lastRow - 1, 8).clearContent();
  }

  const data = sourceSheet.getDataRange().getDisplayValues();
  if (data.length < 5) {
    Logger.log("⚠️ Таблица слишком маленькая или пустая.");
    return;
  }

  let outputRows = [];
  
  // --- ШАГ 1: ПОИСК ГРУПП И СВЯЗЬ С ПОТОКАМИ ---
  let groupsRowIndex = -1;
  let groupColumns = {}; // { "Название группы": ИндексКолонки }
  let sortedGroupNames = [];
  let groupStreams = {}; // { "Название группы": ID_потока }

  // Ищем строку с заголовками групп (сканируем первые 25 строк)
  for (let r = 0; r < Math.min(25, data.length); r++) {
    const rowText = data[r].join(" ").toLowerCase();
    if (rowText.includes("группа") || rowText.includes("гр.")) {
      groupsRowIndex = r;
      for (let c = 0; c < data[r].length; c++) {
        let cell = data[r][c].toString().trim();
        // Проверка на наличие слова "группа" или "гр."
        if (cell.toLowerCase().includes("группа") || cell.toLowerCase().includes("гр.")) {
          groupColumns[cell] = c;
          sortedGroupNames.push(cell);
          
          // Привязываем поток
          if (STREAMS[cell]) {
            groupStreams[cell] = STREAMS[cell];
          } else {
            Logger.log(`⚠️ Группа "${cell}" не найдена в настройках STREAMS! Пропущена.`);
          }
        }
      }
      Logger.log(`✅ Найдено групп: ${sortedGroupNames.length}. Курс установлен: ${COURSE_NUMBER}`);
      break;
    }
  }

  if (groupsRowIndex === -1) {
    Logger.log("❌ Не найдена строка с группами! Проверьте заголовки таблицы.");
    return;
  }

  const firstCol = Math.min(...Object.values(groupColumns));
  const lastCol = Math.max(...Object.values(groupColumns));

  // --- ШАГ 2: ОСНОВНОЙ ЦИКЛ ОБРАБОТКИ ---
  let currentDay = "";
  let buffer = {}; // Хранит все пары: ключ "Course|Group|Day|Time"
  let lastTimeGlobal = null;
  
  // Хранилище данных ПОТОКОВ на текущий момент времени
  // Ключ: "StreamID|Day|Time", Значение: { subject, teacher, type }
  let streamData = {}; 

  for (let r = groupsRowIndex + 1; r < data.length; r++) {
    const row = data[r];
    const rowFullText = row.join(" ").toLowerCase();

    if (rowFullText.trim() === "") continue;

    // 1. ОПРЕДЕЛЕНИЕ ДНЯ НЕДЕЛИ (ищем во всей строке)
    let dayFound = false;
    for (let key in DAYS_MAP) {
      if (rowFullText.includes(key)) {
        currentDay = DAYS_MAP[key];
        dayFound = true;
        break;
      }
    }
    if (!currentDay) continue; // Если день не найден, пропускаем строку

    // 2. ОПРЕДЕЛЕНИЕ ВРЕМЕНИ (ищем во всей строке)
    let currentTime = null;
    for (let c = 0; c < row.length; c++) {
      let cell = row[c].toString().trim();
      // Ищем паттерн времени (8.15, 8:15, 8.15-9.35)
      if (cell.match(/\d{1,2}[.:]\d{2}/)) {
        currentTime = cell;
        break;
      }
    }

    // Если время изменилось, сбрасываем контекст потоков
    if (currentTime && currentTime !== lastTimeGlobal) {
      lastTimeGlobal = currentTime;
      streamData = {}; 
    } else if (!currentTime && lastTimeGlobal) {
      currentTime = lastTimeGlobal;
    }
    
    if (!currentTime) continue;

    // 3. СБОР ДАННЫХ ПОТОКА (ЛЕКЦИИ)
    // Сканируем строку, чтобы найти предмет и преподавателя для каждого потока
    let tempStreamCandidates = {}; 

    for (let gName of sortedGroupNames) {
      const colIdx = groupColumns[gName];
      if (colIdx >= row.length) continue;
      
      const streamId = groupStreams[gName];
      if (!streamId) continue;

      if (!tempStreamCandidates[streamId]) {
        tempStreamCandidates[streamId] = { subject: "", teacher: "", count: 0 };
      }

      let cell = row[colIdx] ? row[colIdx].toString().trim() : "";
      
      if (cell) {
        // Проверка на преподавателя
        if (isTeacherStrict(cell)) {
          if (!tempStreamCandidates[streamId].teacher) {
            tempStreamCandidates[streamId].teacher = cell;
          }
        } 
        // Проверка на длинный предмет (Лекция)
        else if (cell.length > 10 && !isRoomStrict(cell)) {
          if (!tempStreamCandidates[streamId].subject) {
            tempStreamCandidates[streamId].subject = cell;
          }
          tempStreamCandidates[streamId].count++;
        }
      }
    }

    // Сохраняем найденные данные потоков в глобальное хранилище streamData
    for (let sId in tempStreamCandidates) {
      const candidate = tempStreamCandidates[sId];
      // Если предмет найден хотя бы в одной группе потока или есть преподаватель с титулом
      if (candidate.subject || (candidate.teacher && /профессор|доцент/i.test(candidate.teacher))) {
        
        const sKey = `${sId}|${currentDay}|${currentTime}`;
        
        if (!streamData[sKey]) {
          streamData[sKey] = { subject: "", teacher: "", type: "" };
        }
        
        if (!streamData[sKey].subject && candidate.subject) {
          streamData[sKey].subject = candidate.subject;
          streamData[sKey].type = "Лекция";
        }
        if (!streamData[sKey].teacher && candidate.teacher) {
          streamData[sKey].teacher = candidate.teacher;
        }
      }
    }

    // 4. СБОР ДАННЫХ ДЛЯ КАЖДОЙ ГРУППЫ
    for (let gName of sortedGroupNames) {
      const colIndex = groupColumns[gName];
      if (colIndex >= row.length) continue;

      const streamId = groupStreams[gName];
      const timeKey = currentTime; // Используем последнее известное время
      if (!timeKey || !streamId) continue;

      const bufferKey = `${COURSE_NUMBER}|${gName}|${currentDay}|${timeKey}`;
      
      // Инициализация буфера
      if (!buffer[bufferKey]) {
        buffer[bufferKey] = {
          course: COURSE_NUMBER,
          day: currentDay,
          time: timeKey,
          group: gName,
          subject: "",
          teacher: "",
          room: "",
          type: ""
        };
      }
      
      const entry = buffer[bufferKey];
      const sKey = `${streamId}|${currentDay}|${currentTime}`;
      const sInfo = streamData[sKey];

      // Читаем ячейку группы
      let cellValue = row[colIndex] ? row[colIndex].toString().trim() : "";

      // ЛОГИКА ПРИОРИТЕТОВ:
      
      // 1. Предмет
      if (cellValue && !isRoomStrict(cellValue) && !isTeacherStrict(cellValue) && cellValue.length >= 2) {
        // Если в ячейке группы есть свой текст (аббревиатура) -> он главный
        entry.subject = cellValue;
      } else if (!entry.subject && sInfo && sInfo.subject) {
        // Если своего нет, но есть у потока -> берем у потока
        entry.subject = sInfo.subject;
        entry.type = sInfo.type || "Лекция";
      }

      // 2. Преподаватель
      if (cellValue && isTeacherStrict(cellValue)) {
        entry.teacher = cellValue;
      } else if (!entry.teacher && sInfo && sInfo.teacher) {
        entry.teacher = sInfo.teacher;
      }

      // 3. Аудитория
      if (cellValue && isRoomStrict(cellValue)) {
        entry.room = cleanRoom(cellValue);
      }
    }
  }

  // --- ШАГ 3: ФИНАЛИЗАЦИЯ И ВЫГРУЗКА ---
  for (let key in buffer) {
    const item = buffer[key];
    
    if (!item.subject && !item.teacher && !item.room) continue;
    if (!item.subject && !item.teacher && item.room) continue; // Шум

    if (item.subject) {
      // Расшифровка аббревиатур
      let finalSubj = item.subject;
      if (SUBJECT_DICT[finalSubj.toUpperCase()]) {
        finalSubj = SUBJECT_DICT[finalSubj.toUpperCase()];
      } else {
        for (let abbr in SUBJECT_DICT) {
          if (finalSubj.startsWith(abbr)) {
            finalSubj = SUBJECT_DICT[abbr];
            break;
          }
        }
      }
      item.subject = finalSubj;

      // Определение типа
      if (!item.type) {
        const lower = item.subject.toLowerCase();
        if (lower.includes("лекц") || (item.teacher && /профессор|доцент/i.test(item.teacher) && item.subject.length > 15)) {
          item.type = "Лекция";
        } else if (lower.includes("лаб")) {
          item.type = "Лабораторная";
        } else if (lower.includes("практ") || lower.includes("семин")) {
          item.type = "Практика";
        } else {
          item.type = "Занятие";
        }
      }

      outputRows.push([
        item.course,
        item.day,
        item.time,
        item.group,
        item.subject,
        item.type,
        item.teacher || "",
        item.room || ""
      ]);
    }
  }

    if (outputRows.length > 0) {
    targetSheet.getRange(3, 1, outputRows.length, 8).setValues(outputRows);
    
    Logger.log(`🎉 УСПЕХ! Создано записей: ${outputRows.length}`);
  }
}

// Вспомогательные функции
function isTeacherStrict(val) {
  return /[А-Я]\.[А-Я]\./.test(val) || /преподаватель|ассистент|профессор|доцент/i.test(val);
}

function isRoomStrict(val) {
  return /^\d{3,4}(\s?[А-Яа-яФМОфмо]*)?$/.test(val);
}

function cleanRoom(val) {
  return val.replace(/\s+/g, ' ').trim();
}
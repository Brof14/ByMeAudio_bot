# ByMeAudio

Telegram-бот для расшифровки голосовых сообщений, видеокружков, аудио и видео в текст.

Распознавание речи выполняется **локально на VPS** с помощью Faster-Whisper. Файлы не отправляются во внешние сервисы распознавания.

- Поддерживаются голосовые сообщения, видеокружки, аудиофайлы и видеофайлы.
- Русский язык используется по умолчанию; можно включить автоопределение языка.
- Длинный текст отправляется отдельным TXT-файлом.
- Есть очередь запросов, ограничения размера и длительности, статистика и рассылка администратора.
- Данные статистики хранятся в SQLite.
- Запуск и перезапуск управляются Docker Compose.

**Проверка подписки не используется.** Бот не обращается к ByMeVPN, платёжным системам или внешнему серверу лицензирования. Для работы нужен только токен Telegram-бота и VPS.

---

## Быстрый запуск на новом VPS

Инструкция рассчитана на чистый **Ubuntu 22.04 или 24.04 x64**. Нужен VPS с доступом в интернет.

Рекомендуемая конфигурация: **2 vCPU, 4 ГБ RAM и 10 ГБ диска**. Модель `base` работает на CPU. На более слабом сервере можно выбрать `tiny`, а на мощном — более крупную модель.

Открывать порты, настраивать домен, SSL, webhook или отдельную базу данных не нужно.

### 1. Установите Docker

Подключитесь к VPS по SSH и выполните команды:

```bash
sudo apt update
sudo apt install -y ca-certificates curl

sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc

echo \
  "Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc" | \
  sudo tee /etc/apt/sources.list.d/docker.sources > /dev/null

sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
```

Проверьте установку:

```bash
sudo docker --version
sudo docker compose version
```

### 2. Скачайте проект

```bash
cd /opt
sudo git clone https://github.com/Brof14/ByMeAudio_bot.git
sudo chown -R "$USER":"$USER" /opt/ByMeAudio_bot
cd /opt/ByMeAudio_bot
```

### 3. Настройте токен

Создайте файл настроек:

```bash
cp .env.example .env
nano .env
```

Обязательно укажите токен, полученный у [@BotFather](https://t.me/BotFather):

```dotenv
BOT_TOKEN=сюда_вставьте_токен_бота
```

При необходимости укажите Telegram ID администратора:

```dotenv
ADMIN_IDS=123456789
```

Если администраторов несколько, перечислите ID через запятую:

```dotenv
ADMIN_IDS=123456789,987654321
```

Если рассылка не нужна, оставьте `ADMIN_IDS` пустым. Остальные параметры можно не менять.

Сохраните файл и ограничьте доступ к нему:

```bash
chmod 600 .env
```

**Не отправляйте файл `.env` в GitHub и никому не передавайте токен бота.**

### 4. Запустите бота

Находясь в каталоге `/opt/ByMeAudio_bot`, выполните:

```bash
sudo docker compose up -d --build
```

Проверьте, что контейнер запущен:

```bash
sudo docker compose ps
```

Посмотрите журнал:

```bash
sudo docker compose logs -f --tail=100 bot
```

Первый запуск может занять больше времени: Docker скачает зависимости, а бот — модель распознавания и модель VAD. Они сохраняются в Docker volume и не скачиваются заново при обычном перезапуске.

Остановить просмотр журнала можно сочетанием `Ctrl+C` — сам бот продолжит работать.

После запуска откройте бота в Telegram и отправьте `/start`.

---

## Настройки

Все параметры находятся в файле `.env`. Для обычного запуска достаточно заполнить только `BOT_TOKEN`.

| Параметр | По умолчанию | Назначение |
|---|---:|---|
| `BOT_TOKEN` | — | **Обязательный.** Токен от BotFather |
| `ADMIN_IDS` | пусто | Telegram ID администраторов через запятую |
| `WHISPER_MODEL` | `base` | Модель распознавания: например, `tiny`, `base`, `small` |
| `WHISPER_BEAM_SIZE` | `2` | Точность/скорость поиска, диапазон 1–10 |
| `WHISPER_CPU_THREADS` | `0` | Число CPU-потоков; 0 — автоматически |
| `TRANSCRIPTION_LANGUAGE` | `ru` | Язык распознавания; `auto` — автоопределение |
| `MAX_FILE_SIZE_MB` | `20` | Максимальный размер файла, до 20 МБ |
| `MAX_DURATION_SECONDS` | `900` | Максимальная длительность аудио, от 30 до 3600 секунд |
| `MAX_PENDING_JOBS` | `4` | Максимум одновременно принятых запросов, включая текущий |
| `USER_COOLDOWN_SECONDS` | `3` | Пауза между запросами одного пользователя |
| `DB_PATH` | `data/audio_bot.db` | Путь к SQLite; в Docker задан автоматически |
| `LOG_PATH` | `bot.log` | Путь к журналу; в Docker задан автоматически |

После изменения `.env` перезапустите контейнер:

```bash
sudo docker compose up -d
```

### Какую модель выбрать

- `tiny` — быстрее и требует меньше ресурсов, но распознаёт менее точно.
- `base` — значение по умолчанию, разумный баланс для небольшого VPS.
- `small` и крупнее — потенциально точнее, но требуют больше RAM и CPU и работают медленнее.

Модель загружается автоматически при первом запуске. Для слабого VPS начните с `WHISPER_MODEL=tiny`.

---

## Команды бота

| Команда | Действие |
|---|---|
| `/start` | Главное меню |
| `/help` | Инструкция по использованию |
| `/stats` | Личная статистика |
| `/privacy` | Информация о конфиденциальности |
| `/delete_me` | Удалить сохранённую статистику |
| `/broadcast текст` | Рассылка от имени администратора |

Рассылка доступна только ID, указанным в `ADMIN_IDS`.

## Управление на VPS

Все команды выполняются из каталога проекта:

```bash
cd /opt/ByMeAudio_bot
```

**Посмотреть состояние:**

```bash
sudo docker compose ps
```

**Посмотреть последние логи:**

```bash
sudo docker compose logs --tail=100 bot
```

**Следить за логами в реальном времени:**

```bash
sudo docker compose logs -f bot
```

**Перезапустить:**

```bash
sudo docker compose restart bot
```

**Остановить:**

```bash
sudo docker compose down
```

Команда `down` останавливает контейнер, но сохраняет данные в Docker volumes.

## Обновление бота

Чтобы установить последнюю версию из ветки `main`:

```bash
cd /opt/ByMeAudio_bot
sudo git pull --ff-only
sudo docker compose up -d --build
```

Проверить результат:

```bash
sudo docker compose ps
sudo docker compose logs --tail=100 bot
```

База данных и кэш модели сохраняются при пересборке контейнера.

**Не используйте `docker compose down -v` для обычной остановки или обновления.** Флаг `-v` удаляет volumes, в которых находятся база данных и загруженные модели.

---

## Перенос на другой VPS

Бот можно без изменений перенести на другой VPS. Проверка подписки, привязка к IP-адресу или зависимость от конкретного сервера отсутствуют.

Порядок переноса:

1. На старом VPS остановите бота: `sudo docker compose down`.
2. На новом VPS выполните установку Docker и шаги запуска из этой инструкции.
3. Перенесите файл `.env` на новый сервер и проверьте `BOT_TOKEN`.
4. Запустите бота командой `sudo docker compose up -d --build`.

**Важно: одновременно должен работать только один экземпляр бота с одним токеном.** Если старый VPS продолжает получать обновления, Telegram может возвращать ошибку `Conflict: terminated by other getUpdates request`. Поэтому сначала остановите старый экземпляр, затем запускайте новый.

Docker volumes не переносятся между VPS автоматически. На новом сервере модель скачается заново. SQLite-база со статистикой и списком пользователей для рассылки тоже останется на старом сервере. Если эти данные нужны, перенесите файл базы отдельно; если нет — можно запустить бота с чистой базой.

---

## Устранение проблем

### Бот не запускается

Проверьте журнал:

```bash
sudo docker compose logs --tail=200 bot
```

Убедитесь, что в `.env` указан правильный `BOT_TOKEN`, без кавычек и лишних пробелов.

### Ошибка `Conflict: terminated by other getUpdates request`

С тем же токеном уже работает другой процесс. Остановите его на старом VPS или найдите второй контейнер/процесс бота. Не запускайте два экземпляра long polling одновременно.

### Первый запуск долго ничего не отвечает

При первом старте скачиваются модель Whisper и модель VAD. Проверьте логи и доступ VPS в интернет. После успешной загрузки модели остаются в Docker volume.

### Контейнер перезапускается или VPS не хватает памяти

Посмотрите логи и свободную память:

```bash
free -h
df -h
sudo docker compose logs --tail=200 bot
```

Уменьшите модель до `WHISPER_MODEL=tiny`, при необходимости снизьте `MAX_PENDING_JOBS` и `MAX_DURATION_SECONDS`, затем выполните `sudo docker compose up -d`.

---

## Как работает обработка и хранение данных

- Распознавание выполняется на CPU через Faster-Whisper в режиме int8.
- Аудио и текст расшифровок не сохраняются в SQLite и не отправляются во внешний сервис распознавания.
- В SQLite сохраняются Telegram ID, username, имя, даты активности и счётчики использования.
- Telegram используется для получения исходных файлов и отправки результата.
- Очередь запросов находится в памяти. При перезапуске незавершённая обработка не восстанавливается.
- По умолчанию бот обрабатывает сообщения только в личных чатах.
- Запускайте только один экземпляр long polling на один токен.

## Проверки для разработчиков

Локальный запуск без Docker:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Укажите BOT_TOKEN в .env
python bot.py
```

Проверки проекта:

```bash
python -m pip install -r requirements-dev.txt
python -m compileall -q app bot.py tests
ruff check .
python -m pytest -q
```

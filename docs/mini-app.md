# Подключение дашборда как Telegram Mini App

Mini App открывается через `/app` и кнопку «Открыть дашборд в Telegram». В `/panel`, `/dashboard` и сводке `/publish` эта кнопка появляется после настройки. Приложение показывает текущий набор координатора из SQLite и сохраняет графики и фильтры Dash.

## Запуск на Windows

Установите зависимости в виртуальном окружении. Для Mini App используется Waitress. В первом PowerShell введите токен того же бота скрытым вводом и укажите разрешённые ID через запятую. Сервер использует токен для проверки подписи, присланной Telegram. Токен остаётся в окружении этого терминала и процесса приложения.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$secureToken = Read-Host 'Токен Telegram-бота' -AsSecureString
$env:TELEGRAM_BOT_TOKEN = [System.Net.NetworkCredential]::new('', $secureToken).Password
$env:BOT_ALLOWED_CHAT_IDS = '123456789'
$env:TELEGRAM_MINI_APP_ONLY = '1'
.\.venv\Scripts\python.exe app.py
```

Этот режим слушает `127.0.0.1:8051`. Направьте на него публичный HTTPS-адрес через существующий обратный прокси или временный [Cloudflare Quick Tunnel](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/). Для демонстрации с установленным `cloudflared` запустите в отдельном терминале `cloudflared tunnel --url http://127.0.0.1:8051`.

Запустите один экземпляр бота в другом PowerShell. Настройте токен и ID по README и задайте `TELEGRAM_MINI_APP_URL` с путём `/telegram`. В примере замените домен на адрес вашего HTTPS-сервера. Если переопределён `SNAPSHOT_DB`, укажите одинаковый абсолютный путь в обоих процессах.

```powershell
$env:TELEGRAM_MINI_APP_URL = 'https://your-public-host.example/telegram'
.\.venv\Scripts\python.exe bot.py
```

В личном Telegram-чате отправьте `/demo`, затем `/app` и нажмите «Открыть дашборд в Telegram». Проверьте четыре показателя и фильтр «Последние 30 дней». Для рабочего журнала используйте `/publish` и «Обновить из бота» в приложении. Если срок действия сеанса истёк, закройте Mini App и откройте его заново из бота.

Обычный дашборд запускается отдельно на порту 8050 без `TELEGRAM_MINI_APP_ONLY`. На порту 8051 доступны только данные, полученные после проверки Telegram `initData` и разрешённого ID. Временный адрес Quick Tunnel меняется после перезапуска туннеля. Для длительного размещения используйте постоянный HTTPS-адрес. [Документация Telegram Mini Apps](https://core.telegram.org/bots/webapps).

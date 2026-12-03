# Публикация на GitHub

Код и история коммитов хранятся в [репозитории art1162/DashBoard](https://github.com/art1162/DashBoard). Полный проект РГР находится в ветке `codex/telegram-bot`. Ветка `development` содержит проверенную версию для демонстрации.

Клонируйте рабочую ветку проекта, установите зависимости и запустите тесты по README.

```powershell
git clone --branch codex/telegram-bot https://github.com/art1162/DashBoard.git
cd DashBoard
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Разработчик с правом записи сохраняет свои изменения локальным коммитом и отправляет их в рабочую ветку командой `git push origin codex/telegram-bot`.

[Wiki проекта доступна в WEEEK](https://app.weeek.net/s/vmeste-v-shkolu-document-ODg3NjQxfGEzNDBhMGEwLTU1MzctNGZkNC1hZGRmLTE5MDhiMWI0MzIyOA==). Ссылки на неё и [актуальную BPMN-схему](../bpmn.png) собраны в разделе «Материалы РГР» в README на GitHub.

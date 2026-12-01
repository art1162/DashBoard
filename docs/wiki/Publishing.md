# Публикация на GitVerse

При необходимости войдите или зарегистрируйтесь на GitVerse. Создайте новый репозиторий `vmeste-v-shkolu-bot` без автоматической инициализации. Для учебной передачи выберите приватный репозиторий, а доступ преподавателю настройте по правилам курса.

В командах замените `YOUR_LOGIN` на свой логин или скопируйте HTTPS-адрес из меню **Код → Клонирование**. Команды выполняются из папки `DashBoard` после создания локальных веток. В новый репозиторий проверенная версия отправляется как `main`, имя `origin` остаётся у существующего источника.

```powershell
git remote add gitverse https://gitverse.ru/YOUR_LOGIN/vmeste-v-shkolu-bot.git
git push -u gitverse development:main
git push -u gitverse development
git push -u gitverse codex/telegram-bot
git ls-remote --heads gitverse
```

Проверьте клонирование в соседнюю папку. После клонирования установите зависимости и запустите тесты по `README.md`.

```powershell
git clone https://gitverse.ru/YOUR_LOGIN/vmeste-v-shkolu-bot.git ..\vmeste-v-shkolu-bot
git -C ..\vmeste-v-shkolu-bot branch -a
```

Для демонстрации Wiki создайте в репозитории четыре страницы из заготовок `Home.md`, `Domain.md`, `Process.md` и `Demo.md`. Если в профиле репозитория нет вкладки «Вики», проверьте её наличие в настройках репозитория. Свяжите страницы ссылками на их фактические URL. На главной странице укажите прямые ссылки на README и файлы из `docs/`, чтобы преподаватель мог открыть их из Wiki.

Справка GitVerse — [создание репозитория](https://gitverse.ru/docs/gitverse/basics/quick-start/), [клонирование](https://gitverse.ru/docs/collaborative/repositories/guides/repository-workflow/clone-repository) и [работа с Wiki](https://gitverse.ru/docs/collaborative/wiki/quick-start).

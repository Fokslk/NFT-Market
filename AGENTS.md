# AGENTS.md

## Публикация версий

- Репозиторий: <https://github.com/Fokslk/Cheapest-NFT-Market>.
- После каждого завершённого набора изменений обновляй `CHANGELOG.md` и отправляй коммит в `main`.
- Перед коммитом запускай `python -m unittest discover -s tests -v`, `py_compile` и `pyflakes` по изменённым файлам.
- Сообщения коммитов — Conventional Commits: `feat:`, `fix:`, `docs:`, `chore(release): vX.Y`.
- Для новой версии: обнови `APP_VERSION` в `ui_theme.py`, добавь раздел в `CHANGELOG.md`, создай тег `vX.Y`, выполни `git push origin main --tags` и создай GitHub Release.
- Никогда не коммить `x.session`, `*.session`, `settings.json`, `sessions/`, `thumbs/` и `.ui-preview/`.

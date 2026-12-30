# GPT Researcher в PDLC

Базовый сценарий PDLC-TASK-142 использует штатный веб-интерфейс FastAPI из
GPT Researcher v3.9.1. Приложение размещается по адресу `/research/` и создаёт
отчёты по публичным веб-источникам. Base SSR поставляет общую шапку и селектор.
Общий брендинг загружается из публичного runtime-каталога Admin, меню аккаунта получает `account/presentation` подтверждённого пользователя Central Auth и использует POST logout. Central Auth подтверждает вход и допуск к приложению. Отчёты и их файлы доступны
допущенным пользователям общей студии.

## Установка

Используйте checkout Base `325d668afdc41f9790ea08e105929f5297f5d1fa`
с подготовленными зависимостями UI. Из корня GPT Researcher экспортируйте
пакет в каталог сборки и проверьте его содержимое штатным экспортёром.

```sh
node "$BASE/base-modules/ui/scripts/export-ssr.mjs" --out pdlc/base-ui
node "$BASE/base-modules/ui/scripts/export-ssr.mjs" --out pdlc/base-ui --check
docker build --platform linux/amd64 --file pdlc/Dockerfile \
  --build-context base-ui=pdlc/base-ui \
  --build-arg SOURCE_REVISION="$RESEARCHER_COMMIT" \
  --tag "pdlc/gpt-researcher:$RESEARCHER_COMMIT" .
```

Dockerfile устанавливает Python-зависимости из `pdlc/requirements.lock`.

| Параметр | Назначение |
| --- | --- |
| `PDLC_PUBLIC_ORIGIN` | Внешний HTTPS origin приложения |
| `PDLC_AUTH_ISSUER` | Публичный issuer Central Auth |
| `PDLC_AUTH_INTERNAL_ORIGIN` | Внутренний HTTP origin Central Auth |
| `PDLC_ADMIN_INTERNAL_ORIGIN` | Внутренний HTTP origin каталога Admin |
| `OPENAI_BASE_URL` | Внутренний OpenAI-compatible endpoint AI Hub с `/v1` |
| `OPENAI_API_KEY` | Ключ отдельного клиента AI Hub из хранилища секретов |
| `FAST_LLM`, `SMART_LLM`, `STRATEGIC_LLM` | Выбранный профиль AI Hub в формате `pdlc_aihub:<slug>` |
| `RETRIEVER` | `duckduckgo` в upstream, веб-поиск через DDGS |
| `CONTEXT_FILTER` | `keyword` для локального ранжирования без внешнего сервиса |

OIDC client и application key используют имя `gpt-researcher`. Зарегистрируйте
полный callback `<PDLC_PUBLIC_ORIGIN>/research/sso/callback`. Включите приложение
в каталог Admin с `ui.render` и `health.read`. Проксируйте `/research/*` с
сохранением пути и поддержкой WebSocket. Внутренний probe использует `GET /health`.
Контейнер пишет файлы отчётов в `/app/outputs`. Подключите том в эту директорию.

## Проверка

Выполняйте CI, сборку и публикацию образа через [Forge](https://github.com/FerrPOINT/services-base/blob/main/docs/CI_CONVENTION.md) для точного SHA. Для локальной проверки используйте штатные команды проекта.

На стенде откройте приложение из селектора PDLC. Задайте тему про публичный
источник и проверьте ход исследования, отчёт, открытие ссылок и скачивание
Markdown. Без допуска страница, результаты и WebSocket должны отклонять
запрос. После обновления сопоставьте SHA, digest запущенного образа и
публичный адрес, затем повторите сценарий в браузере.

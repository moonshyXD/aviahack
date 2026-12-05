# Lumo

Lumo сверяет загруженные инструкции и нормативные документы между собой и с опубликованным авиационным корпусом. Ветка `dev` содержит API и агент в корне, веб-интерфейс в `frontend/`, сбор и публикацию корпуса в `sites/`.

## Запуск из одного клона

Нужны Node.js 22.12 или новее и Docker Compose v2. Выполните команды из корня репозитория.

```bash
npm --prefix frontend ci
npm --prefix frontend run build
export TROUT_WEB_DIR="$PWD/frontend/dist" TROUT_PORT=5188
```

Для сверки с опубликованным корпусом понадобятся работающий стек `sites`, локальные веса E5 и файл доступа читателя S3. Порядок подготовки описан в [инструкции по загрузке корпуса](sites/ingestion/README.md), [настройке поиска](sites/docs/CORPUS_MCP.md) и [настройке доступа к оригиналам](service/README.md#снимок-из-sites).

```bash
export LUMO_SITES_DIR="$PWD/sites"
export LUMO_MODELS_DIR="$PWD/sites/.venv/corpus-models"
docker compose -p aviahack-lumo-ts -f compose.yaml -f compose.sites.yaml up -d --build
```

Откройте [Lumo](http://127.0.0.1:5188/). Чтобы запустить демонстрацию только с локальными документами, используйте базовую конфигурацию `docker compose -p trout-demo up -d --build` после сборки интерфейса и установки `TROUT_WEB_DIR` и `TROUT_PORT`.

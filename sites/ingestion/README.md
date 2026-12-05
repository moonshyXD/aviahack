# Загрузка исходных документов

Из корня репозитория запустите `python3 -m ingestion.stack`. Команда поднимает локальный Compose-проект `sites`, создаёт бакет `aviation-corpus`, реестр `corpus.observations` и схемы Data Vault в базе `registry` и отдельную базу метаданных Airflow. Данные и журнал Airflow сохраняются в именованных томах. Первый запуск создаёт закрытый файл `.env.ingestion` с паролями и ключами. Сохраните его вместе с томами для следующих запусков.

| Сервис | Адрес с этой машины |
|---|---|
| Airflow | [Открыть DAG](http://127.0.0.1:18080/dags/collect_source_documents) |
| MinIO | [Консоль](http://127.0.0.1:19001), S3 API на `http://127.0.0.1:19000` |
| PostgreSQL | `127.0.0.1:15432`, база `registry` |
| Elasticsearch | [Состояние кластера](http://127.0.0.1:19200/_cluster/health) |

MinIO использует сборку Coollabs из исходников MinIO, закреплённую по digest. Для входа в консоль используйте `corpus-admin` и `MINIO_ROOT_PASSWORD` из `.env.ingestion`. Загрузчик пишет от имени `corpus-writer` с правами на свой бакет. Пароль пользователя Airflow `admin` можно посмотреть локально командой `python3 -m ingestion.stack exec airflow cat /opt/airflow/simple_auth_manager_passwords.json.generated`. [Сборка MinIO](https://github.com/coollabsio/minio)

## Что собирает DAG

`collect_source_documents` запускается каждый день в 00:00 UTC. У каждой директивы своя задача и свои повторы. Первая очередь берёт из раздела 5 Т1 пять PDF по ATR 72. Это директивы [2021-0020](https://ad.easa.europa.eu/ad/2021-0020), [2021-0213](https://ad.easa.europa.eu/ad/2021-0213), [2022-0064](https://ad.easa.europa.eu/ad/2022-0064), [2022-0201](https://ad.easa.europa.eu/ad/2022-0201) и [2024-0053](https://ad.easa.europa.eu/ad/2024-0053). [Оригинал задания Т1](https://drive.google.com/open?id=1z51G2SbJneALH2XyzroMlTV8vwjdQ1Ox)

Затем DAG проверяет [директиву проекта 2021-0084 по RRJ-95](https://ad.easa.europa.eu/ad/2021-0084) и одну страницу [каталога по ATR 72](https://ad.easa.europa.eu/search/simple/result/?fi_action=simple&fi_keyword=ATR+72). По умолчанию это первая страница, до 20 строк выдачи. Для более ранних записей укажите `catalog_page` при запуске. Загрузчик выбирает директивы EASA с ATR 72 в дереве типов и основной PDF директивы. У отменённой или заменённой директивы название берётся из первой страницы PDF, если издатель поместил в заголовок карточки статус.

### Как обновляются хранилища

1. **S3.** Загрузчик сохраняет полученные байты и время в `pending/events/`, пишет оригиналы в `originals/sha256/` и создаёт квитанцию в `events/<хеш ID прогона>/`. После этого временный архив можно удалить. При повторе той же задачи загрузчик читает квитанцию или временный архив. Отдельная задача `prepare_legacy` восстанавливает старые записи из `pending/<uuid>.zip`, сохраняя исходные UUID и время. Если сбор любой обязательной или дополнительной ветки завершился ошибкой, Airflow останавливает прогон до PostgreSQL. Пустая папка ручной загрузки допустима.
2. **PostgreSQL.** Задача `update_postgres` переносит старые записи и события текущего прогона в одной транзакции. При переходе со старой версии `db-init` сохраняет снимок `corpus.observations` в `corpus.bootstrap_observations`. Загрузчик сверяет SHA-256 исходных байтов, сохраняет редакции, карточки и фрагменты в схеме `rv` и продолжает вести прежний реестр. Для PDF адресуемый фрагмент — страница, для DOCX — абзац, для TXT — строка. Если у PDF нет текстового слоя, загрузчик сохраняет оригинал и редакцию, а в `corpus.text_extraction` записывает `no_text` и ноль фрагментов. Такой PDF можно открыть из S3. Для полнотекстового поиска по нему потребуется OCR. Остальные документы попадают в индекс в обычном порядке.
3. **Elasticsearch.** После коммита задача `update_elasticsearch` строит новый индекс по снимку PostgreSQL. Она проверяет результаты пакетной записи, обновляет индекс, сверяет число фрагментов и переключает алиас `aviation-corpus-fragments`. Ошибка записи оставляет в поиске прежнюю версию. Индекс охватывает сохранённые публикации редакций. Поле `latest_observed` указывает на последние полученные байты в потоке редакции, источника и языка. Юридический статус на дату анализа определяется отдельно.

Чтобы повторить сбой, в Airflow очистите упавшую задачу и её зависимые задачи в том же прогоне. Повтор PostgreSQL использует квитанции S3, повтор Elasticsearch читает базу. Новый запуск DAG получает другой ID и свою группу событий.

### Ссылки между исходными документами

При обновлении PostgreSQL тот же экстрактор разбирает текстовые ссылки из страниц PDF с текстовым слоем, абзацев DOCX и строк TXT. Для уже загруженных документов используются сохранённые фрагменты. В `rv.reference_observations` видны отдельные цитаты, буквальное обозначение цели и состояние разрешения. `rv.document_reference_edges` даёт одну строку на исходную редакцию, целевой документ и тип связи. Когда цель поступает позже, представление связывает её с сохранённым доказательством по точному обозначению. История байтов и SHA-256 следующего файла доступны в `rv.s_edition_artifact_scd2`.

Граф использует последние однозначно наблюдавшиеся байты. Факты из предыдущих файлов по-прежнему доступны в представлении наблюдений вместе с адресом исходного файла и URL загрузки. Для ручных файлов укажите в боковом JSON `number`, чтобы цель можно было сопоставить по точному номеру.

```sql
SELECT source_filename, source_url, source_address, quote, target_code, resolution_status
FROM rv.reference_observations
WHERE relation_kind = 'supersedes'
ORDER BY source_filename, source_locator;
```

### Первый переход со старого загрузчика

Начальный снимок `corpus.bootstrap_observations` создаётся один раз. Перед обновлением остановите ручной запуск старого DAG и дождитесь завершения активных прогонов. Поставьте DAG на паузу в Airflow и проверьте список запусков командой `python3 -m ingestion.stack exec -T airflow airflow dags list-runs collect_source_documents`. Если между проверкой и паузой появился ещё один прогон, дайте ему завершиться и снова поставьте DAG на паузу. Остановите прочие процессы, которые напрямую пишут в `corpus.observations`.

Когда в списке нет запусков в состояниях `running` и `queued`, остановите старый Airflow командой `python3 -m ingestion.stack stop airflow`. Затем обновите файлы проекта и запустите `python3 -m ingestion.stack`. Сервис `db-init` создаст снимок после завершения старых записей. Снимите DAG с паузы и запустите его. Дальнейшие прогоны регистрируют новые события по квитанциям в S3.

## Ручные файлы Росавиации

Положите скачанные открытые PDF, DOCX или TXT в [data/rosaviatsiya/](../data/rosaviatsiya/). Файлы должны лежать прямо в этой папке. Для незавершённой загрузки используйте расширение `.part`, затем переименуйте файл. Лимит одного документа составляет 48 МиБ. Папка смонтирована в Airflow только для чтения. DAG проверяет её при каждом запуске. Пустая папка допустима.

При наличии реквизитов положите рядом файл с тем же именем и суффиксом `.json`. Например, `directive.pdf.json` для `directive.pdf`. Поддерживаются строки `number`, `title`, `source_url` и `downloaded_at`. Для даты скачивания укажите время со смещением UTC. Все поля необязательны. При отсутствии реквизитов реестр сохраняет имя файла и фактическое время импорта, а поля издателя остаются пустыми.

## Запуск и проверка

```bash
python3 -m ingestion.stack ps
python3 -m ingestion.stack exec -T airflow airflow dags trigger collect_source_documents
python3 -m ingestion.stack exec -T airflow airflow dags trigger collect_source_documents --conf '{"catalog_page":2}'
python3 -m ingestion.stack exec -T db psql -U registry -d registry -c \
  'SELECT number, title, filename, file_key, first_received_at FROM corpus.observations ORDER BY source, number;'
```

Проверить поиск по тексту конкретной директивы можно через алиас корпуса. В ответе `_source.address.page` указывает страницу, а `s3_key` — оригинал.

```bash
curl -fsS 'http://127.0.0.1:19200/aviation-corpus-fragments/_search' \
  -H 'Content-Type: application/json' \
  -d '{"query":{"bool":{"filter":{"term":{"doc_id":"2024-0053"}},"must":{"match_phrase":{"text":"Certification Maintenance Requirements"}}}}}'
```

[Следующий шаг — проверка всех вариантов гибридного поиска на реальных данных](../docs/HYBRID_SEARCH_BENCHMARK.md#следующий-шаг-проверка-на-реальных-документах).

После перезапуска Docker четыре сервиса стенда поднимаются автоматически. Для ручной остановки выполните `python3 -m ingestion.stack stop`. После такой остановки запустите `python3 -m ingestion.stack`, чтобы вернуться к тем же томам и настройкам.

Compose проверяет готовность Airflow по состоянию базы метаданных, планировщика, процессора DAG и triggerer. Если любой компонент сообщает о сбое, контейнер получает состояние `unhealthy` даже при ответе API с кодом HTTP 200. [Проверка состояния Airflow](https://airflow.apache.org/docs/apache-airflow/stable/administration-and-deployment/logging-monitoring/check-health.html)

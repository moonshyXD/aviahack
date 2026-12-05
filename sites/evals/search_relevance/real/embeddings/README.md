# Повтор сравнения E5 и BGE-M3

[Отчёт](../../../../docs/EASA_EMBEDDING_EXPERIMENT.md) описывает методику, оценки и выбор кандидатов. В `summary.json` сохранены результаты по группам, пропуски и SHA-256 моделей, манифеста и разметки. В `rankings.json.gz` сохранена выдача всех 960 запросов, включая адреса и время.

Для запуска нужны Python 3.12, локальный Elasticsearch 8.11.0 и пакеты `requests==2.34.2`, `numpy==2.5.5`, `onnxruntime==1.32.0`, `tokenizers==0.23.3`, `pypdf==6.21.4`. Разложите файлы в каталоге моделей. Извлечение страниц и раннер сверяют данные и веса по хешам записанного прогона.

| Каталог | Веса `model_quantized.onnx` | `tokenizer.json` |
|---|---|---|
| `small` | [E5-small](https://huggingface.co/Xenova/multilingual-e5-small/resolve/761b726/onnx/model_quantized.onnx) | [Токенизатор](https://huggingface.co/Xenova/multilingual-e5-small/resolve/761b726/tokenizer.json) |
| `base` | [E5-base](https://huggingface.co/Xenova/multilingual-e5-base/resolve/d59ab9ac3405fabf723089ec5577010211014c99/onnx/model_quantized.onnx) | [Токенизатор](https://huggingface.co/Xenova/multilingual-e5-base/resolve/d59ab9ac3405fabf723089ec5577010211014c99/tokenizer.json) |
| `m3` | [BGE-M3 INT8](https://huggingface.co/baby2008/bge-m3-onnx-int8/resolve/main/model_quantized.onnx) | [Токенизатор](https://huggingface.co/baby2008/bge-m3-onnx-int8/resolve/main/tokenizer.json) |

Команды из корня репозитория используют отдельный рабочий каталог. Подготовка скачивает публичные PDF по ссылкам из архивного манифеста и сверяет 93 извлечённые страницы. Раннер создаёт временный индекс на локальном тестовом Elasticsearch, удаляет его по завершении и пишет результаты в рабочий каталог.

```bash
export PYTHONPATH=sites
runner=sites/evals/search_relevance/real/embeddings
python -B "$runner/prepare.py" --work /tmp/easa-embedding-replay
python -B "$runner/run.py" --work /tmp/easa-embedding-replay \
  --models /path/to/embedding-models --endpoint http://127.0.0.1:9200
```

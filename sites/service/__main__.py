import os
from pathlib import Path

from psycopg import OperationalError
from waitress import serve

from .agent_cli import LocalAgent
from .elastic import Elasticsearch
from .http_api import create_app
from .repository import Postgres
from .usecases import Demo


def main():
    root = Path(__file__).resolve().parents[1]
    repo = Postgres(os.environ["DATABASE_URL"])
    repo.initialize()
    demo = Demo(repo, LocalAgent(root), Elasticsearch(os.environ["ELASTICSEARCH_URL"]))
    app = create_app(demo, root / "web")
    app.register_error_handler(OperationalError, lambda _: (
        {"type": "about:blank", "status": 503, "detail": "PostgreSQL недоступен."},
        503, {"Content-Type": "application/problem+json"}))
    serve(app, host="0.0.0.0", port=8080, max_request_body_size=24 * 1024**2)


if __name__ == "__main__":
    main()

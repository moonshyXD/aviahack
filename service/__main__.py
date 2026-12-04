import os
from pathlib import Path

from psycopg import OperationalError
import uvicorn

from .agent_cli import LocalAgent
from .elastic import Elasticsearch
from .http_api import create_app, problem
from .repository import Postgres
from .usecases import Demo


def main():
    root = Path(__file__).resolve().parents[1]
    repo = Postgres(os.environ["DATABASE_URL"])
    repo.initialize()
    demo = Demo(repo, LocalAgent(root), Elasticsearch(os.environ["ELASTICSEARCH_URL"]))
    app = create_app(demo, root / "web")
    app.add_exception_handler(OperationalError, lambda request, exc: problem(503, "PostgreSQL недоступен."))
    uvicorn.run(app, host="0.0.0.0", port=8080)


if __name__ == "__main__":
    main()

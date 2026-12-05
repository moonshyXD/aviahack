import os
from pathlib import Path

from psycopg import OperationalError
import uvicorn

from agent.model_extraction import deepseek_enabled
from .agent_cli import LocalAgent
from .elastic import Elasticsearch
from .http_api import create_app, problem
from .repository import Postgres
from .usecases import Demo


def configured_corpus():
    if search := os.environ.get("SITES_READER_URL"):
        from botocore.config import Config
        from botocore.session import get_session
        from .sites_corpus import SitesCorpus
        client = get_session().create_client("s3", endpoint_url=os.environ["SITES_S3_URL"], region_name="us-east-1",
                                             config=Config(connect_timeout=4, read_timeout=12, retries={"max_attempts": 2}))
        return SitesCorpus(search, client, os.environ["SITES_BUCKET"], os.getenv("SITES_SEARCH_PUBLICATION"))
    return None


def main():
    root = Path(__file__).resolve().parents[1]
    repo = Postgres(os.environ["DATABASE_URL"])
    repo.initialize()
    demo = Demo(repo, LocalAgent(root), Elasticsearch(os.environ["ELASTICSEARCH_URL"]), configured_corpus())
    app = create_app(demo, root / "web", deepseek_available=deepseek_enabled())
    app.add_exception_handler(OperationalError, lambda request, exc: problem(503, "PostgreSQL недоступен."))
    uvicorn.run(app, host="0.0.0.0", port=8080)


if __name__ == "__main__":
    main()

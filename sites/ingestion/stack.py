import base64
import os
from pathlib import Path
import secrets
import sys
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parents[1]


def create_settings(path: Path) -> None:
    if path.exists():
        return
    passwords = {
        key: secrets.token_hex(32) for key in (
            "MINIO_ROOT_PASSWORD", "CORPUS_S3_PASSWORD", "CORPUS_DB_PASSWORD",
            "AIRFLOW_DB_PASSWORD", "AIRFLOW_JWT_SECRET",
        )
    }
    passwords["AIRFLOW_FERNET_KEY"] = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    write_settings(path, passwords)


def write_settings(path: Path, passwords: dict[str, str]) -> None:
    with NamedTemporaryFile(mode="w", dir=path.parent, prefix=".ingest-secrets-", delete=False) as tmp:
        temporary = Path(tmp.name)
        try:
            for key, value in passwords.items():
                tmp.write(f"{key}={value}\n")
            tmp.flush()
            try:
                os.link(temporary, path)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    os.chdir(ROOT)
    settings = ROOT / ".env.ingestion"
    create_settings(settings)
    reader = ROOT / ".env.corpus-reader"
    if not reader.exists():
        write_settings(reader, {"CORPUS_MCP_PASSWORD": secrets.token_hex(32)})
    arguments = sys.argv[1:] or ["up", "--build", "-d", "--wait", "db", "search", "s3", "airflow", "corpus-search-reader"]
    os.execvp("docker", [
        "docker", "compose", "-p", "sites", "--env-file", str(settings), "--env-file", str(reader),
        "-f", "compose.yaml", "-f", "compose.ingest.yaml", *arguments,
    ])

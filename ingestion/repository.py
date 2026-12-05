from dataclasses import asdict
from datetime import datetime

import psycopg

from ingestion.domain import Observation


class PostgresRegistry:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def record(self, observation: Observation, received: datetime) -> None:
        with psycopg.connect(self.dsn, connect_timeout=8) as conn:
            record_observation(conn, observation, received)


def record_observation(conn, observation: Observation, received: datetime) -> None:
    values = {**asdict(observation), "fingerprint": observation.fingerprint, "received": received}
    conn.execute(
        """
        INSERT INTO corpus.observations (
            fingerprint, source, reference, filename, number, title, file_url, file_sha256,
            file_key, card_url, card_sha256, card_key, downloaded_at, first_received_at, last_received_at
        ) VALUES (
            %(fingerprint)s, %(source)s, %(reference)s, %(filename)s, %(number)s,
            %(title)s, %(file_url)s, %(file_sha256)s, %(file_key)s, %(card_url)s,
            %(card_sha256)s, %(card_key)s, %(downloaded_at)s, %(received)s, %(received)s
        )
        ON CONFLICT (fingerprint) DO UPDATE SET
            first_received_at = LEAST(corpus.observations.first_received_at, EXCLUDED.first_received_at),
            last_received_at = GREATEST(corpus.observations.last_received_at, EXCLUDED.last_received_at)
        """,
        values,
    )

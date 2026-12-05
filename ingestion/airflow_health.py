import json
import sys
from urllib.request import urlopen


COMPONENTS = ("metadatabase", "scheduler", "dag_processor", "triggerer")
HEALTH_URL = "http://127.0.0.1:8080/api/v2/monitor/health"


def unhealthy_components(url: str) -> list[str]:
    with urlopen(url, timeout=5) as response:
        report = json.load(response)
    return [name for name in COMPONENTS if (report.get(name) or {}).get("status") != "healthy"]


def main(url: str = HEALTH_URL) -> int:
    unhealthy = unhealthy_components(url)
    if unhealthy:
        print("Unhealthy Airflow components: " + ", ".join(unhealthy), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

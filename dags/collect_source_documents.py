from datetime import datetime, timedelta, timezone

from airflow.sdk import DAG, Param, get_current_context, task
from airflow.providers.standard.operators.empty import EmptyOperator

from ingestion.easa_ids import PROJECT_DOCUMENT, STARTER


with DAG(
    dag_id="collect_source_documents",
    description="Collect originals in S3, load the Data Vault, then publish the corpus search index",
    schedule="@daily", start_date=datetime(2026, 1, 1, tzinfo=timezone.utc), catchup=False,
    max_active_runs=1, max_active_tasks=2, is_paused_upon_creation=False,
    default_args={"retries": 2, "retry_delay": timedelta(seconds=20)},
    params={"catalog_page": Param(1, type="integer", minimum=1, maximum=500)},
) as dag:
    @task(do_xcom_push=False)
    def save_easa(number: str):
        from ingestion.runtime import collect_directive
        collect_directive(get_current_context()["run_id"], number)

    @task(trigger_rule="all_done")
    def discover_catalog():
        from ingestion.runtime import collect_catalog
        context = get_current_context()
        return collect_catalog(context["run_id"], context["params"]["catalog_page"])

    @task
    def list_manual():
        from ingestion.manual import filenames
        from ingestion.runtime import inbox
        return filenames(inbox())

    @task(do_xcom_push=False)
    def import_manual(filename: str):
        from ingestion.runtime import collect_manual
        collect_manual(get_current_context()["run_id"], filename)

    @task
    def prepare_legacy():
        from ingestion.runtime import archive
        archive().prepare_legacy()

    @task(trigger_rule="none_failed")
    def update_postgres():
        from ingestion.runtime import update_vault
        return update_vault(get_current_context()["run_id"])

    @task
    def update_elasticsearch():
        from ingestion.runtime import update_search
        return update_search()

    required = save_easa.override(task_id="required_easa", priority_weight=10).expand(number=list(STARTER))
    required_saved = EmptyOperator(task_id="required_documents_saved")
    required >> required_saved
    discovered = discover_catalog()
    required >> discovered
    known = save_easa.override(task_id="known_easa", trigger_rule="all_done")(PROJECT_DOCUMENT)
    required >> known
    catalog = save_easa.override(task_id="catalog_easa").expand(number=discovered)
    manual_files = list_manual()
    imported = import_manual.expand(filename=manual_files)

    additional_saved = EmptyOperator(task_id="additional_sources_saved", trigger_rule="none_failed")
    for result in (discovered, known, catalog, manual_files, imported):
        result >> additional_saved
    postgres = update_postgres()
    [required_saved, additional_saved, prepare_legacy()] >> postgres
    postgres >> update_elasticsearch()

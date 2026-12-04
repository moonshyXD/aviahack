import base64
import binascii
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

from flask import Flask, jsonify, request, send_file, send_from_directory
from flask.json.provider import DefaultJSONProvider
from werkzeug.exceptions import HTTPException

from .domain import Conflict, Invalid, Missing, Source, Submission, Unavailable, filename
from .usecases import Demo


class Json(DefaultJSONProvider):
    ensure_ascii = False

    @staticmethod
    def default(value):
        if isinstance(value, (datetime, date)):
            return value.isoformat()
        return DefaultJSONProvider.default(value)


def fields(value, expected):
    if not isinstance(value, dict) or set(value) != set(expected):
        raise Invalid("Ожидаются поля: " + ", ".join(sorted(expected)) + ".")
    return value


def text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\x00" in value:
        raise Invalid("Пустое или слишком длинное текстовое поле.")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise Invalid("В текстовом поле недопустимые символы Unicode.") from error
    return value.strip()


def identifier(value):
    try:
        return UUID(text(value, 36))
    except ValueError as error:
        raise Invalid("Некорректный UUID.") from error


def source(value):
    fields(value, {"name", "content_base64"})
    name = filename(value["name"])
    try:
        data = base64.b64decode(value["content_base64"], validate=True)
    except (ValueError, TypeError, binascii.Error) as error:
        raise Invalid("Содержимое файла должно быть в base64.") from error
    if not data:
        raise Invalid("Файл пуст.")
    return Source(name, data)


def submission(set_id=None, preview=False):
    data = request.get_json()
    if preview and isinstance(data, dict):
        data.setdefault("operation_id", str(uuid4()))
    expected = {"operation_id", "analysis_date"}
    fields(data, expected | ({"base_run_id", "file", "replace_name"} if set_id else {"name", "files"}))
    try:
        raw = data["analysis_date"]
        day = date.fromisoformat(raw)
        if day.isoformat() != raw:
            raise ValueError
    except (TypeError, ValueError) as error:
        raise Invalid("Укажите дату в формате YYYY-MM-DD.") from error
    key = identifier(data["operation_id"])
    if set_id is not None:
        replaced = data["replace_name"]
        return Submission(key, day, (source(data["file"]),), set_id=set_id,
                          base_run_id=identifier(data["base_run_id"]),
                          replace_name=filename(replaced) if replaced is not None else None)
    if not isinstance(data["files"], list) or not 1 <= len(data["files"]) <= 32:
        raise Invalid("Укажите от 1 до 32 файлов.")
    return Submission(key, day, tuple(source(f) for f in data["files"]), name=text(data["name"], 160))


def create_app(demo: Demo, web: Path):
    app = Flask(__name__, static_folder=None)
    app.json = Json(app)
    app.config["MAX_CONTENT_LENGTH"] = 24 * 1024**2

    def problem(status, detail):
        return jsonify(type="about:blank", status=status, detail=detail), status, {
            "Content-Type": "application/problem+json"}

    for cls, code in ((Invalid, 422), (Conflict, 409), (Missing, 404), (Unavailable, 503)):
        app.register_error_handler(cls, lambda exc, status=code: problem(status, str(exc)))
    app.register_error_handler(HTTPException, lambda exc: problem(exc.code, exc.description))
    app.register_error_handler(500, lambda _: problem(500, "Внутренняя ошибка сервиса."))

    @app.get("/")
    def index():
        return send_from_directory(web, "index.html")

    @app.get("/<path:asset>")
    def static_asset(asset):
        if asset.startswith("api/"):
            raise Missing("Ресурс API не найден.")
        return send_from_directory(web, asset)

    @app.get("/api/sets")
    def sets():
        return jsonify(items=demo.registry.sets())

    def publish(job):
        run, created = demo.submit(job)
        return jsonify(run), 201 if created else 200, {"Location": f"/api/runs/{run['run_id']}"}

    @app.post("/api/sets")
    def upload():
        return publish(submission())

    @app.post("/api/sets/<uuid:set_id>/revisions")
    def revision(set_id):
        return publish(submission(set_id))

    @app.post("/api/sets/<uuid:set_id>/revision-preview")
    def preview(set_id):
        return jsonify(demo.preview(submission(set_id, preview=True)))

    @app.get("/api/runs/<uuid:run_id>")
    def run(run_id):
        row = demo.registry.run(run_id)
        row.pop("head")
        return jsonify(row)

    @app.get("/api/runs/<uuid:run_id>/files")
    def files(run_id):
        return jsonify(items=demo.registry.files(run_id))

    @app.get("/api/runs/<uuid:run_id>/files/<name>")
    def download(run_id, name):
        item = demo.registry.source(run_id, name)
        return send_file(BytesIO(item.data), mimetype="application/octet-stream", as_attachment=True,
                         download_name=item.name)

    @app.get("/api/runs/<uuid:run_id>/cards")
    def cards(run_id):
        return jsonify(items=demo.cards(run_id))

    @app.get("/api/runs/<uuid:run_id>/cards/<path:case_id>")
    def card(run_id, case_id):
        return jsonify(demo.card(run_id, case_id))

    @app.get("/api/alerts")
    def alerts():
        items = demo.registry.alerts()
        return jsonify(items=items, unread_count=sum(item["read_at"] is None for item in items))

    @app.put("/api/alerts/<uuid:alert_id>/read")
    def read(alert_id):
        return jsonify(demo.registry.mark_read(alert_id))

    @app.post("/api/runs/<uuid:run_id>/sync")
    def sync(run_id):
        return jsonify(demo.sync(run_id))

    @app.get("/api/runs/<uuid:run_id>/search")
    def search(run_id):
        return jsonify(items=demo.search(run_id, text(request.args.get("q"), 500)))

    return app

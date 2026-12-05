import base64
import binascii
import json
import re
import unicodedata
from datetime import date
from pathlib import Path
from typing import Annotated
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.convertors import UUIDConvertor, register_url_convertor
from starlette.exceptions import HTTPException
from starlette.routing import Match
from starlette.staticfiles import StaticFiles

from .domain import Conflict, Invalid, Missing, Source, Submission, Unavailable, filename
from .reports import MEDIA_TYPES, render_report
from .provenance import is_web_url, observation_time
from .decisions import Decision
from .usecases import Demo


MAX_REQUEST_BYTES = 24 * 1024**2


class CanonicalUUID(UUIDConvertor):
    regex = "[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"


register_url_convertor("canonical_uuid", CanonicalUUID())


def problem(status: int, detail: str, headers=None) -> JSONResponse:
    return JSONResponse({"type": "about:blank", "status": status, "detail": detail}, status_code=status,
                        media_type="application/problem+json", headers=headers)


async def json_body(request: Request):
    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type != "application/json" and not (media_type.startswith("application/") and media_type.endswith("+json")):
        raise HTTPException(415, "Требуется Content-Type application/json.")
    try:
        declared_size = int(request.headers.get("content-length", "0"))
    except ValueError as error:
        raise HTTPException(400, "Некорректный Content-Length.") from error
    if declared_size > MAX_REQUEST_BYTES:
        raise HTTPException(413, "Размер запроса превышает 24 МиБ.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_REQUEST_BYTES:
            raise HTTPException(413, "Размер запроса превышает 24 МиБ.")
        body.extend(chunk)
    try:
        return await run_in_threadpool(json.loads, body)
    except (ValueError, RecursionError) as error:
        raise HTTPException(400, "Некорректный JSON.") from error


JsonBody = Annotated[object, Depends(json_body)]


def attachment(item: Source, request: Request) -> Response:
    fallback = unicodedata.normalize("NFKD", item.name).encode("ascii", "ignore").decode()
    disposition = 'attachment; filename="' + fallback.replace('"', '\\"') + '"'
    if fallback != item.name:
        disposition += "; filename*=UTF-8''" + quote(item.name, safe="")
    headers = {"Content-Disposition": disposition, "Accept-Ranges": "bytes"}
    requested = request.headers.get("range")
    if not requested or request.headers.get("if-range"):
        return Response(item.data, media_type="application/octet-stream", headers=headers)

    size = len(item.data)
    span = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", requested.strip(), re.IGNORECASE)
    invalid = HTTPException(416, "The server cannot provide the requested range.",
                            headers={"Content-Range": f"bytes */{size}"})
    if not span or not any(span.groups()):
        raise invalid
    try:
        start = int(span[1]) if span[1] else max(size - int(span[2]), 0)
        end = min(int(span[2]) + 1, size) if all(span.groups()) else size
    except ValueError as exc:
        raise invalid from exc
    if start >= end:
        raise invalid
    headers["Content-Range"] = f"bytes {start}-{end - 1}/{size}"
    return Response(item.data[start:end], status_code=206, media_type="application/octet-stream", headers=headers)


def fields(value, expected, optional=()):
    if not isinstance(value, dict) or not expected <= value.keys() <= expected.union(optional):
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
    fields(value, {"name", "content_base64"}, {"source_url", "observed_at"})
    name = filename(value["name"])
    try:
        data = base64.b64decode(value["content_base64"], validate=True)
    except (ValueError, TypeError, binascii.Error) as error:
        raise Invalid("Содержимое файла должно быть в base64.") from error
    if not data:
        raise Invalid("Файл пуст.")
    if "source_url" in value and not is_web_url(value["source_url"]):
        raise Invalid("Укажите полный HTTP(S) URL источника без логина и пароля.")
    observed = observation_time(value["observed_at"]) if "observed_at" in value else None
    return Source(name, data, value.get("source_url"), observed)


def submission(data, set_id=None, preview=False, mode="template"):
    if preview and isinstance(data, dict):
        data.setdefault("operation_id", str(uuid4()))
    expected = {"operation_id", "analysis_date"}
    fields(data, expected | ({"base_run_id", "file", "replace_name"} if set_id else {"name", "files"}), optional=() if set_id else ("include_corpus",))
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
        return Submission(key, day, (source(data["file"]),), set_id=set_id, analysis_mode=mode,
                          base_run_id=identifier(data["base_run_id"]),
                          replace_name=filename(replaced) if replaced is not None else None)
    if not isinstance(data["files"], list) or not 1 <= len(data["files"]) <= 32:
        raise Invalid("Укажите от 1 до 32 файлов.")
    include = data.get("include_corpus", False)
    if not isinstance(include, bool):
        raise Invalid("include_corpus должен быть логическим значением.")
    return Submission(key, day, tuple(source(f) for f in data["files"]), name=text(data["name"], 160),
                      include_corpus=include, analysis_mode=mode)


def create_app(demo: Demo, web: Path, *, deepseek_available: bool = False):
    app = FastAPI(openapi_url=None, redirect_slashes=False)
    static = StaticFiles(directory=web, check_dir=False)
    read_methods = ["GET", "HEAD"]

    @app.get("/api/analysis-modes")
    def analysis_modes():
        return JSONResponse({"template": True, "deepseek": deepseek_available}, headers={"Cache-Control": "no-store"})

    def analysis_mode(request: Request):
        mode = request.headers.get("X-Analysis-Mode", "template")
        if mode not in ("template", "deepseek"):
            raise Invalid("Неизвестный режим сверки.")
        if mode == "deepseek" and not deepseek_available:
            raise Unavailable("На стенде не настроен ключ DeepSeek. Доступен режим по шаблону.")
        return mode

    def allow(request: Request):
        methods = {method for route in app.routes if route.matches(request.scope)[0] != Match.NONE
                   for method in route.methods}
        return {"Allow": ", ".join(sorted(methods))}

    def http_error(request: Request, exc: HTTPException):
        headers = allow(request) if exc.status_code == 405 else exc.headers
        return problem(exc.status_code, exc.detail, headers)

    domain_status = {Invalid: 422, Conflict: 409, Missing: 404, Unavailable: 503}
    for cls, code in domain_status.items():
        app.add_exception_handler(cls, lambda request, exc, status=code: problem(status, str(exc)))
    app.add_exception_handler(HTTPException, http_error)
    app.add_exception_handler(Exception, lambda request, exc: problem(500, "Внутренняя ошибка сервиса."))

    @app.api_route("/api/sets", methods=read_methods)
    def sets():
        return {"items": demo.registry.sets()}

    def publish(job):
        run, created = demo.submit(job)
        return JSONResponse(jsonable_encoder(run), status_code=201 if created else 200,
                            headers={"Location": f"/api/runs/{run['run_id']}"})

    @app.post("/api/sets")
    def upload(data: JsonBody, mode: str = Depends(analysis_mode)):
        return publish(submission(data, mode=mode))

    @app.post("/api/sets/{set_id:canonical_uuid}/revisions")
    def revision(set_id: UUID, data: JsonBody, mode: str = Depends(analysis_mode)):
        return publish(submission(data, set_id, mode=mode))

    @app.post("/api/sets/{set_id:canonical_uuid}/revision-preview")
    def preview(set_id: UUID, data: JsonBody, mode: str = Depends(analysis_mode)):
        return demo.preview(submission(data, set_id, preview=True, mode=mode))

    @app.api_route("/api/runs/{run_id:canonical_uuid}", methods=read_methods)
    def run(run_id: UUID):
        row = demo.run_with_documents(run_id)
        row.pop("head")
        return row

    @app.get("/api/runs/{run_id:canonical_uuid}/coverage")
    def reading_coverage(run_id: UUID):
        return demo.reading_coverage(run_id)

    @app.api_route("/api/runs/{run_id:canonical_uuid}/files", methods=read_methods)
    def files(run_id: UUID):
        return {"items": demo.registry.files(run_id)}

    @app.api_route("/api/runs/{run_id:canonical_uuid}/export/{fmt}", methods=read_methods)
    def export(run_id: UUID, fmt: str):
        if fmt not in MEDIA_TYPES:
            raise Missing("Поддерживаемые форматы отчёта: docx, html, json.")
        saved = jsonable_encoder(demo.report(run_id))
        return Response(render_report(saved, fmt), media_type=MEDIA_TYPES[fmt],
                        headers={"Content-Disposition": f'attachment; filename="aviahack-{run_id}.{fmt}"',
                                 "X-Content-Type-Options": "nosniff"})

    @app.api_route("/api/runs/{run_id:canonical_uuid}/decisions", methods=read_methods)
    def decisions(run_id: UUID):
        return demo.review(run_id)

    @app.post("/api/runs/{run_id:canonical_uuid}/decisions")
    def save_decision(run_id: UUID, data: JsonBody):
        fields(data, {"operation_id", "case_id", "action", "previous_id", "wording"})
        action = text(data["action"], 16)
        if action != "modified" and data["wording"] is not None:
            raise Invalid("Собственный текст можно сохранить только при изменении правки.")
        command = Decision(identifier(data["operation_id"]), text(data["case_id"], 2048), action,
                           identifier(data["previous_id"]) if data["previous_id"] is not None else None,
                           text(data["wording"], 16000) if action == "modified" else None)
        event, created = demo.registry.record_decision(run_id, command)
        return JSONResponse(jsonable_encoder(event), status_code=201 if created else 200)

    @app.api_route("/api/runs/{run_id:canonical_uuid}/files/{name}", methods=read_methods)
    def download(run_id: UUID, name: str, request: Request):
        return attachment(demo.original(run_id, name), request)

    @app.get("/api/runs/{run_id:canonical_uuid}/files/{name}/text")
    def read_original_text(run_id: UUID, name: str, page: int | None = None):
        return demo.agent.excerpt(demo.original(run_id, name), page)

    @app.api_route("/api/runs/{run_id:canonical_uuid}/cards", methods=read_methods)
    def cards(run_id: UUID):
        return {"items": demo.cards(run_id)}

    @app.api_route("/api/runs/{run_id:canonical_uuid}/cards/{case_id:path}", methods=read_methods)
    def card(run_id: UUID, case_id: str):
        return demo.card(run_id, case_id)

    @app.api_route("/api/alerts", methods=read_methods)
    def alerts():
        items = demo.registry.alerts()
        return {"items": items, "unread_count": sum(item["read_at"] is None for item in items)}

    @app.put("/api/alerts/{alert_id:canonical_uuid}/read")
    def read(alert_id: UUID):
        return demo.registry.mark_read(alert_id)

    @app.post("/api/runs/{run_id:canonical_uuid}/sync")
    def sync(run_id: UUID):
        return demo.sync(run_id)

    @app.api_route("/api/runs/{run_id:canonical_uuid}/search", methods=read_methods)
    def search(run_id: UUID, request: Request):
        terms = request.query_params.getlist("q")
        return {"items": demo.search(run_id, text(terms[0] if terms else None, 500))}

    @app.api_route("/api/corpus/search", methods=read_methods)
    def search_corpus(request: Request):
        return demo.search_corpus(text(request.query_params.get("q"), 500))

    @app.get("/api/corpus/current")
    def current_corpus(mode: str = Depends(analysis_mode)):
        return JSONResponse(jsonable_encoder(demo.current_corpus(mode)), headers={"Vary": "X-Analysis-Mode", "Cache-Control":"no-store"})

    @app.options("/{asset:path}")
    def options(request: Request):
        return Response(headers=allow(request), media_type="text/html")

    @app.api_route("/{asset:path}", methods=read_methods)
    async def static_asset(asset: str, request: Request):
        if asset.startswith("api/"):
            raise Missing("Ресурс API не найден.")
        if (not asset and request.query_params.get("view") == "corpus"
                and "run" not in request.query_params and demo.corpus is not None):
            return RedirectResponse("/?chat=1", headers={"Cache-Control": "no-store"})
        return await static.get_response(asset or "index.html", request.scope)

    return app

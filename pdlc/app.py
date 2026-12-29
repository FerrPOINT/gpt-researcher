"""GPT Researcher's web research interface on the PDLC platform."""

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape

from backend.server.server_utils import handle_websocket_communication
from backend.server.websocket_manager import WebSocketManager
from gpt_researcher.utils.enum import Tone
from pdlc.auth import APPLICATION, CALLBACK, MOUNT, Admission, CentralAuth, required_origin


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
UI = ROOT / "pdlc" / "base-ui"
REPORTS = Path("outputs").resolve()
REPORT_EXTENSIONS = {".pdf", ".docx", ".md", ".json"}
manager = WebSocketManager()
templates = Environment(
    loader=FileSystemLoader([ROOT / "pdlc" / "templates", FRONTEND, UI]),
    autoescape=select_autoescape(),
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    REPORTS.mkdir(exist_ok=True)
    if not (UI / "fingerprint.json").is_file():
        raise RuntimeError("The pinned Base SSR distribution is missing")
    app.state.catalog_origin = required_origin("PDLC_ADMIN_INTERNAL_ORIGIN")
    async with httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False) as http:
        app.state.auth = CentralAuth(http)
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount(MOUNT + "/site/vendor", StaticFiles(directory=FRONTEND / "vendor"))
app.mount(MOUNT + "/static", StaticFiles(directory=FRONTEND / "static"))
app.mount(MOUNT + "/base", StaticFiles(directory=UI, check_dir=False))


@app.middleware("http")
async def page_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if not request.url.path.removeprefix(MOUNT).startswith(("/site/", "/static/", "/base/")):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get(MOUNT + "/site/styles.css")
async def product_css():
    return FileResponse(FRONTEND / "styles.css")


@app.get(MOUNT + "/site/pdlc.css")
async def platform_css():
    return FileResponse(ROOT / "pdlc" / "pdlc.css")


@app.get(MOUNT + "/site/scripts.js")
async def product_js():
    return FileResponse(FRONTEND / "scripts.js", media_type="text/javascript")


async def catalog(auth: CentralAuth, admission: Admission):
    url = app.state.catalog_origin + "/api/v1/runtime/services"
    try:
        response = await auth.http.get(url)
        response.raise_for_status()
        services = response.json()["services"]
        if not isinstance(services, list):
            raise ValueError
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return []
    visible = []
    for service in services:
        if not isinstance(service, dict):
            continue
        key, label, href = (service.get(field) for field in ("key", "label", "ui_url"))
        if not all(isinstance(value, str) and value for value in (key, label, href)):
            continue
        if not admission.admin and key not in admission.applications:
            continue
        parsed = urlsplit(href)
        if href.startswith(auth.origin + "/") or (
            not auth.secure and parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}
            and not parsed.username and not parsed.password
        ):
            visible.append(service)
    return visible


@app.get(MOUNT + "/", response_class=HTMLResponse)
async def research(request: Request):
    auth = app.state.auth
    try:
        admission = await auth.admit(request)
    except HTTPException as error:
        if error.status_code == 401:
            return RedirectResponse(MOUNT + "/login", status_code=303)
        raise
    services, account = await asyncio.gather(catalog(auth, admission), auth.account_presentation(request, admission))
    if admission.deadline <= time.monotonic():
        raise HTTPException(503, "Срок подтверждения прав закончился. Обновите страницу.")
    content = templates.get_template("research.html").render(
        mount=MOUNT, account=account, services=services, application=APPLICATION,
    )
    return HTMLResponse(content, headers={
        "Content-Security-Policy": "frame-ancestors 'self'; object-src 'none'; base-uri 'self'",
    })


@app.get(MOUNT + "/login")
async def login() -> RedirectResponse:
    return app.state.auth.begin()


@app.get(CALLBACK)
async def callback(request: Request, state: str = "", code: str = ""):
    return await app.state.auth.finish(request, state, code)


@app.post(MOUNT + "/logout")
async def logout(request: Request) -> RedirectResponse:
    return app.state.auth.logout(request)


@app.get(MOUNT + "/outputs/{filename}")
async def output(request: Request, filename: str):
    await app.state.auth.admit(request)
    path = (REPORTS / filename).resolve()
    if path.parent != REPORTS or path.suffix not in REPORT_EXTENSIONS or not path.is_file():
        raise HTTPException(404, "Файл отчёта не найден.")
    return FileResponse(path, filename=filename, media_type="application/octet-stream")


def prepare_research(message: str) -> str:
    if message in {"ping", "stop"}:
        return message
    if not message.startswith("start "):
        raise ValueError("Доступен запуск исследования по открытым веб-источникам.")
    try:
        value = json.loads(message[6:])
        if not isinstance(value, dict):
            raise ValueError
        task = value["task"].strip()
        tone = value["tone"]
        if not task or len(task) > 4000 or tone not in Tone.__members__:
            raise ValueError
        if (
            value.get("report_source") != "web"
            or value.get("report_type") != "research_report"
            or any(value.get(key) for key in ("mcp_enabled", "mcp_configs", "document_urls", "source_urls", "headers"))
        ):
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError):
        raise ValueError("Укажите тему и выберите обычный отчёт по открытым веб-источникам.") from None
    return "start " + json.dumps({
        "task": task,
        "report_type": "research_report",
        "report_source": "web",
        "tone": tone,
        "source_urls": [],
        "document_urls": [],
    })


def check_research_settings() -> None:
    required = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "FAST_LLM", "SMART_LLM", "STRATEGIC_LLM", "RETRIEVER")
    if any(not os.environ.get(key, "").strip() for key in required):
        raise ValueError("Не настроена модель или веб-поиск. Обратитесь к администратору PDLC.")


@app.websocket(MOUNT + "/ws")
async def research_socket(socket: WebSocket):
    auth = app.state.auth
    try:
        auth.require_origin(socket)
        admission = await auth.admit(socket)
    except HTTPException as error:
        await socket.send_denial_response(JSONResponse({"detail": error.detail}, status_code=error.status_code))
        return

    async def accept_message(message: str) -> str | None:
        if message.startswith("start "):
            await auth.admit(socket)
        try:
            prepared = prepare_research(message)
            if prepared.startswith("start "):
                check_research_settings()
            return prepared
        except ValueError as error:
            await socket.send_json({"type": "error", "output": str(error)})
            return None

    async def recheck_access() -> None:
        current = admission
        while True:
            await asyncio.sleep(max(0, min(15, current.deadline - time.monotonic() - 3)))
            current = await auth.admit(socket)

    await manager.connect(socket)
    worker = asyncio.create_task(handle_websocket_communication(socket, manager, accept_message))
    guard = asyncio.create_task(recheck_access())
    try:
        done, _ = await asyncio.wait({worker, guard}, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except WebSocketDisconnect:
        pass
    except HTTPException:
        await socket.send_json({"type": "error", "output": "Доступ больше не подтверждён. Откройте приложение снова."})
    finally:
        for task in (guard, worker):
            if not task.done():
                task.cancel()
        await asyncio.gather(guard, worker, return_exceptions=True)
        await manager.disconnect(socket)

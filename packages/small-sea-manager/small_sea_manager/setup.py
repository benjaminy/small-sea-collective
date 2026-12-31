"""The page that asks who a new participant is, before the Manager can run."""

import pathlib

import uvicorn
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from starlette.background import BackgroundTask

from small_sea_manager.provisioning import create_new_participant

templates = Jinja2Templates(directory=pathlib.Path(__file__).parent / "templates")


def create_setup_app(root_dir: str, finished) -> FastAPI:
    """Ask for a name, create the participant, then call finished(participant_hex)."""
    app = FastAPI(title="Small Sea Manager")
    app.state.participant_hex = None

    def page(request: Request, **context):
        return templates.TemplateResponse(request, "setup.html", {"created": False, **context})

    @app.get("/", response_class=HTMLResponse)
    async def ask(request: Request):
        if app.state.participant_hex:
            # The new page keeps asking until the Manager itself answers here.
            return HTMLResponse("Starting", status_code=503)
        return page(request)

    @app.post("/", response_class=HTMLResponse)
    async def create(request: Request, nickname: str = Form("")):
        nickname = nickname.strip()
        if app.state.participant_hex is None:
            if not nickname:
                return page(request, error="Please type a name.")
            app.state.participant_hex = create_new_participant(root_dir, nickname)
        response = page(request, created=True, nickname=nickname)
        response.background = BackgroundTask(finished, app.state.participant_hex)
        return response

    return app


def ask_for_new_participant(root_dir: str, port: int) -> str | None:
    """Serve the page until someone has been created. None if stopped first."""
    created = []

    def finished(participant_hex):
        created.append(participant_hex)
        server.should_exit = True

    server = uvicorn.Server(uvicorn.Config(
        create_setup_app(root_dir, finished), host="127.0.0.1", port=port,
        log_level="warning", timeout_graceful_shutdown=2,
    ))
    server.run()
    return created[0] if created else None

"""One logger for the whole backend (Loguru).

    from app.logs import logger
    logger.info("Photo sent in {:.1f}s", seconds)

Lines go to the console and to data/logs/<database name>.log. Uvicorn, FastAPI and library
logs are routed here too. Log what happened, never what was said: no message text, names,
phone numbers, tokens or keys. As a safety net every line is also redacted, and errors show
their type and place in the code but not their text, which can quote private data.
"""

import logging
import re
import sys
import traceback
from pathlib import Path

from loguru import logger

from app.config import ROOT, Settings

__all__ = ["logger", "setup", "where"]

FORMAT = (
    "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <7} | chat {extra[chat]: <4} | {message}"
    " ({extra[place]})"
)
NUMBER = re.compile(r"(?<![\w.])\+?\d{10,20}(?![\w.])")
_secrets: list[str] = []


def _clean(record):
    text = record["message"]
    for secret in _secrets:
        text = text.replace(secret, "[secret]")
    record["message"] = NUMBER.sub("[number]", text)
    record["extra"].setdefault("place", f"{record['name']}:{record['line']}")


def where(exc: BaseException) -> str:
    """ "ValueError at app/worker.py:210 in process": enough to find a bug, no private text."""
    name = type(exc).__name__
    frames = traceback.extract_tb(exc.__traceback__)
    if not frames:
        return name
    # The deepest line of our own code is the useful one, not a library's.
    ours = [f for f in frames if Path(f.filename).is_relative_to(ROOT / "app")]
    frame = (ours or frames)[-1]
    path = Path(frame.filename)
    shown = path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.name
    return f"{name} at {shown}:{frame.lineno} in {frame.name}"


class _Forward(logging.Handler):
    """Passes standard library logging (Uvicorn, FastAPI, SDKs) to Loguru."""

    def emit(self, record: logging.LogRecord):
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        text = record.getMessage()
        if record.exc_info and record.exc_info[1]:
            text += ": " + where(record.exc_info[1])
        logger.bind(place=record.name).log(level, "{}", text)


def _console(level: str):
    logger.add(sys.stderr, format=FORMAT, level=level, backtrace=False, diagnose=False)


def setup(settings: Settings) -> Path | None:
    """Start console and file logging. Returns the log file, if there is one."""
    _secrets[:] = sorted(
        {
            value.get_secret_value()
            for _, value in settings
            if hasattr(value, "get_secret_value") and len(value.get_secret_value()) >= 8
        },
        key=len,
        reverse=True,
    )
    logger.remove()
    _console(settings.log_level)
    path = None
    if settings.log_to_file:
        # One file per database: only one agent may use a database, so files never clash.
        path = ROOT / "data" / "logs" / (settings.database_path.stem + ".log")
        logger.add(
            path,
            format=FORMAT,
            level=settings.log_level,
            rotation="10 MB",
            retention=10,
            encoding="utf-8",
            backtrace=False,
            diagnose=False,  # diagnose prints variable values: tokens and customer messages
        )
    logging.basicConfig(handlers=[_Forward()], level=logging.INFO, force=True)
    for name in list(logging.root.manager.loggerDict):
        if name.split(".")[0] in {"uvicorn", "fastapi"}:
            other = logging.getLogger(name)
            other.handlers, other.propagate = [], True
    # app.main logs requests itself. Uvicorn's version prints whole URLs, and the one Meta
    # calls to verify the webhook contains the verify token.
    logging.getLogger("uvicorn.access").disabled = True
    for name in ("httpx", "httpcore", "google_genai", "asyncio"):
        logging.getLogger(name).setLevel(logging.WARNING)
    return path


# Safe defaults for command-line tools and tests, until the server calls setup().
logger.remove()
logger.configure(extra={"chat": "-"}, patcher=_clean)
_console("WARNING")

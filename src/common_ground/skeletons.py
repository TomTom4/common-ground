"""Minimal, runnable service skeletons. Paths are relative to the service folder."""

from __future__ import annotations

FRAMEWORKS = ("fastapi", "django")


def package_name(service: str) -> str:
    return service.replace("-", "_")


def _dockerfile(cmd: str) -> str:
    return f'''\
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY . .
RUN uv sync --no-dev
ENV PORT=8080
CMD ["sh", "-c", "{cmd}"]
'''


def _pyproject(service: str, deps: list[str]) -> str:
    listed = ", ".join(f'"{d}"' for d in deps)
    return f'''\
[project]
name = "{service}"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [{listed}]
'''


def fastapi(service: str) -> dict[str, str]:
    pkg = package_name(service)
    return {
        "pyproject.toml": _pyproject(service, ["fastapi[standard]>=0.115"]),
        "Dockerfile": _dockerfile(f"uv run fastapi run src/{pkg}/main.py --port $PORT"),
        f"src/{pkg}/__init__.py": "",
        f"src/{pkg}/main.py": f'''\
from fastapi import FastAPI

app = FastAPI(title="{service}")


@app.get("/health")
def health() -> dict[str, str]:
    return {{"status": "ok"}}
''',
    }


def django(service: str) -> dict[str, str]:
    pkg = package_name(service)
    return {
        "pyproject.toml": _pyproject(service, ["Django>=5.1", "gunicorn>=23"]),
        "Dockerfile": _dockerfile(f"uv run gunicorn --chdir src {pkg}.wsgi --bind 0.0.0.0:$PORT"),
        "manage.py": f'''\
import os
import sys

if __name__ == "__main__":
    sys.path.insert(0, "src")
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "{pkg}.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)
''',
        f"src/{pkg}/__init__.py": "",
        f"src/{pkg}/settings.py": f'''\
import os

SECRET_KEY = os.environ.get("SECRET_KEY", "change-me")
DEBUG = os.environ.get("DEBUG") == "1"
ALLOWED_HOSTS = ["*"]
ROOT_URLCONF = "{pkg}.urls"
INSTALLED_APPS: list[str] = []
MIDDLEWARE: list[str] = []
DATABASES: dict = {{}}
USE_TZ = True
''',
        f"src/{pkg}/urls.py": '''\
from django.http import JsonResponse
from django.urls import path


def health(request):
    return JsonResponse({"status": "ok"})


urlpatterns = [path("health", health)]
''',
        f"src/{pkg}/wsgi.py": f'''\
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "{pkg}.settings")
application = get_wsgi_application()
''',
    }


def render(framework: str, service: str) -> dict[str, str]:
    return {"fastapi": fastapi, "django": django}[framework](service)

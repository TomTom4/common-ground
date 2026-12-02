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


# ---- static sites (client-side rendering) ------------------------------------
# Each reads /config.json at startup: Terraform writes the URLs of the apps it calls there.

SITE_FRAMEWORKS = ("html", "react")

_CONFIG_JS = """\
const config = await fetch("/config.json").then((r) => r.json());
"""


def html_site(site: str) -> dict[str, str]:
    return {
        "index.html": f"""\
<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{site}</title>
  </head>
  <body>
    <h1>{site}</h1>
    <pre id="config"></pre>
    <script type="module" src="app.js"></script>
  </body>
</html>
""",
        "app.js": _CONFIG_JS + 'document.getElementById("config").textContent = JSON.stringify(config, null, 2);\n',
    }


def react_site(site: str) -> dict[str, str]:
    return {
        "package.json": f"""\
{{
  "name": "{site}",
  "private": true,
  "type": "module",
  "scripts": {{ "dev": "vite", "build": "vite build" }},
  "dependencies": {{ "react": "^19.0.0", "react-dom": "^19.0.0" }},
  "devDependencies": {{ "@vitejs/plugin-react": "^5.0.0", "vite": "^7.0.0" }}
}}
""",
        "vite.config.js": 'import { defineConfig } from "vite";\nimport react from "@vitejs/plugin-react";\n\n'
                          "export default defineConfig({ plugins: [react()] });\n",
        "index.html": f"""\
<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{site}</title>
  </head>
  <body>
    <div id="root"></div>
    <script type="module" src="/src/main.jsx"></script>
  </body>
</html>
""",
        "src/main.jsx": 'import { createRoot } from "react-dom/client";\n\n' + _CONFIG_JS + f"""
function App() {{
  return (
    <main>
      <h1>{site}</h1>
      <pre>{{JSON.stringify(config, null, 2)}}</pre>
    </main>
  );
}}

createRoot(document.getElementById("root")).render(<App />);
""",
    }


def render_site(framework: str, site: str) -> dict[str, str]:
    return {"html": html_site, "react": react_site}[framework](site)

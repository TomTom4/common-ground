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


def worker(name: str) -> dict[str, str]:
    """A long-running loop with no web server: reads its queue (see the env vars it gets)."""
    return {
        "pyproject.toml": _pyproject(name, []),
        "Dockerfile": _dockerfile("uv run python worker.py"),
        "worker.py": f'''\
"""{name}: a worker. It runs all the time and has no URL."""

import time


def handle(message: bytes) -> None:
    print("got", message)


def main() -> None:
    while True:
        # TODO: receive from your queue (its env vars are on this worker), then call handle().
        time.sleep(5)


if __name__ == "__main__":
    main()
''',
    }


def job(name: str) -> dict[str, str]:
    """A script that does its work once and exits: the schedule (or you) starts it again."""
    return {
        "pyproject.toml": _pyproject(name, []),
        "Dockerfile": _dockerfile("uv run python job.py"),
        "job.py": f'''\
"""{name}: a job. It runs once, then exits; a failure exits non-zero."""


def main() -> None:
    # TODO: do the work (its env vars are on this job: databases, buckets, queues...).
    print("{name} done")


if __name__ == "__main__":
    main()
''',
    }


def render(framework: str, service: str) -> dict[str, str]:
    return {"fastapi": fastapi, "django": django}[framework](service)


# ---- static sites (client-side rendering) ------------------------------------
# Vite + TypeScript. Each app reads /config.json at startup: Terraform writes the
# URLs of the apps it calls there.

SITE_FRAMEWORKS = ("vanilla", "react", "vue")

_LOAD_CONFIG = """\
export type Config = Record<string, string>;

/** URLs of the apps this site calls, written by Terraform into config.json. */
export async function loadConfig(): Promise<Config> {
  const response = await fetch("/config.json");
  return response.ok ? response.json() : {};
}
"""


def _package(site: str, deps: dict[str, str], dev: dict[str, str]) -> str:
    def block(d: dict[str, str]) -> str:
        return ",\n".join(f'    "{k}": "{v}"' for k, v in sorted(d.items()))

    return f"""\
{{
  "name": "{site}",
  "private": true,
  "type": "module",
  "scripts": {{
    "dev": "vite",
    "build": "tsc --noEmit && vite build"
  }},
  "dependencies": {{
{block(deps)}
  }},
  "devDependencies": {{
{block({"typescript": "^5.9.0", "vite": "^7.0.0", **dev})}
  }}
}}
"""


def _tsconfig(extra: str = "") -> str:
    return f"""\
{{
  "compilerOptions": {{
    "target": "ES2022",
    "module": "ESNext",
    "moduleResolution": "bundler",
    "lib": ["ES2022", "DOM", "DOM.Iterable"],
    "strict": true,
    "noEmit": true,
    "skipLibCheck": true,
    "types": ["vite/client"]{extra}
  }},
  "include": ["src"]
}}
"""


def _index(site: str, entry: str, root: str = '<div id="app"></div>') -> str:
    return f"""\
<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>{site}</title>
  </head>
  <body>
    {root}
    <script type="module" src="/{entry}"></script>
  </body>
</html>
"""


def vanilla_site(site: str) -> dict[str, str]:
    return {
        "package.json": _package(site, {}, {}).replace('  "dependencies": {\n\n  },\n', ""),
        "tsconfig.json": _tsconfig(),
        "index.html": _index(site, "src/main.ts"),
        "src/config.ts": _LOAD_CONFIG,
        "src/main.ts": f"""\
import {{ loadConfig }} from "./config";

const config = await loadConfig();
document.querySelector<HTMLDivElement>("#app")!.innerHTML = `
  <h1>{site}</h1>
  <pre>${{JSON.stringify(config, null, 2)}}</pre>
`;
""",
    }


def react_site(site: str) -> dict[str, str]:
    return {
        "package.json": _package(
            site,
            {"react": "^19.0.0", "react-dom": "^19.0.0"},
            {"@vitejs/plugin-react": "^5.0.0", "@types/react": "^19.0.0", "@types/react-dom": "^19.0.0"},
        ),
        "tsconfig.json": _tsconfig(',\n    "jsx": "react-jsx"'),
        "vite.config.ts": 'import { defineConfig } from "vite";\nimport react from "@vitejs/plugin-react";\n\n'
                          "export default defineConfig({ plugins: [react()] });\n",
        "index.html": _index(site, "src/main.tsx", '<div id="root"></div>'),
        "src/config.ts": _LOAD_CONFIG,
        "src/main.tsx": f"""\
import {{ createRoot }} from "react-dom/client";
import {{ loadConfig, type Config }} from "./config";

function App({{ config }}: {{ config: Config }}) {{
  return (
    <main>
      <h1>{site}</h1>
      <pre>{{JSON.stringify(config, null, 2)}}</pre>
    </main>
  );
}}

const config = await loadConfig();
createRoot(document.getElementById("root")!).render(<App config={{config}} />);
""",
    }


def vue_site(site: str) -> dict[str, str]:
    return {
        "package.json": _package(site, {"vue": "^3.5.0"}, {"@vitejs/plugin-vue": "^6.0.0", "vue-tsc": "^3.0.0"})
        .replace('"build": "tsc --noEmit && vite build"', '"build": "vue-tsc --noEmit && vite build"'),
        "tsconfig.json": _tsconfig().replace('"include": ["src"]', '"include": ["src/**/*.ts", "src/**/*.vue"]'),
        "vite.config.ts": 'import { defineConfig } from "vite";\nimport vue from "@vitejs/plugin-vue";\n\n'
                          "export default defineConfig({ plugins: [vue()] });\n",
        "index.html": _index(site, "src/main.ts"),
        "src/config.ts": _LOAD_CONFIG,
        "src/env.d.ts": 'declare module "*.vue" {\n  import type { DefineComponent } from "vue";\n'
                        "  const component: DefineComponent;\n  export default component;\n}\n",
        "src/main.ts": """\
import { createApp } from "vue";
import App from "./App.vue";
import { loadConfig } from "./config";

createApp(App, { config: await loadConfig() }).mount("#app");
""",
        "src/App.vue": f"""\
<script setup lang="ts">
import type {{ Config }} from "./config";

defineProps<{{ config: Config }}>();
</script>

<template>
  <main>
    <h1>{site}</h1>
    <pre>{{{{ JSON.stringify(config, null, 2) }}}}</pre>
  </main>
</template>
""",
    }


def render_site(framework: str, site: str) -> dict[str, str]:
    return {"vanilla": vanilla_site, "react": react_site, "vue": vue_site}[framework](site)

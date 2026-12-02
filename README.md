# Common Ground

A concept-level code editor: edit a C4-style model of your system, get real code. See `docs/PLAN.md`.

## Use

```sh
cd your-repo
common-ground          # same as: common-ground open .
```

### With a coding agent

Open-ended requests ("add a Redis cache in front of orders") go to an agent. Typed in the editor's
**Agent** drawer, they wait until an agent picks them up:

```sh
common-ground poll                     # waits for the next request; prints request, about, where, text
# ... the agent changes the code; the canvas updates by itself ...
common-ground reply r1 "Added infra/cache.tf"   # shows under the request in the editor
```

One editor runs per repo: a second `common-ground open` reuses it.

## Develop

```sh
uv tool install --editable .            # global `common-ground` command, linked to this source
uv tool install --editable . --reinstall   # rerun after adding a dependency to pyproject.toml
uv run pytest                           # Python tests
cd web && npm test && npx playwright test   # UI unit + browser tests
cd web && npm run build                 # rebuild the UI into src/common_ground/static/
./scripts/build.sh                      # release: UI + wheel in dist/, fails if the wheel has no UI
```

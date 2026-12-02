# Common Ground

A concept-level code editor: edit a C4-style model of your system, get real code. See `docs/PLAN.md`.

## Use

```sh
cd your-repo
common-ground          # same as: common-ground open .
```

## Develop

```sh
uv tool install --editable .            # global `common-ground` command, linked to this source
uv tool install --editable . --reinstall   # rerun after adding a dependency to pyproject.toml
uv run pytest                           # Python tests
cd web && npm test && npx playwright test   # UI unit + browser tests
cd web && npm run build                 # rebuild the UI into src/common_ground/static/
./scripts/build.sh                      # release: UI + wheel in dist/, fails if the wheel has no UI
```

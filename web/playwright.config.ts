import { defineConfig } from "@playwright/test";

// Repos and running-editor records live outside Playwright's output folder (test-results/):
// Playwright wipes that folder at startup, racing the web servers writing into it.
const EMPTY = { port: 4399, repo: ".e2e/e2e-repo" };
const GCP = { port: 4400, repo: ".e2e/e2e-gcp" };
// Edited by editing.spec.ts: kept apart so the read-only specs never see its changes.
const EDIT_EMPTY = { port: 4401, repo: ".e2e/e2e-edit-empty" };
const EDIT_GCP = { port: 4402, repo: ".e2e/e2e-edit-gcp" };
// Changed on disk by live-reload.spec.ts: its own copy, so other specs never see its files.
const LIVE = { port: 4403, repo: ".e2e/e2e-live" };

const emptyRepo = (repo: string) =>
  `rm -rf ${repo} && mkdir -p ${repo} && printf 'provider = "gcp"\\n' > ${repo}/common-ground.toml`;
const gcpRepo = (repo: string) => `rm -rf ${repo} && cp -R ../tests/fixtures/gcp_basic ${repo}`;

// Running-editor records go here, not in the user's cache; e2e tests run `poll` with the same folder.
export const STATE_DIR = ".e2e/state";
const serve = (port: number, repo: string) =>
  `COMMON_GROUND_STATE_DIR=${STATE_DIR} uv run --project .. common-ground open ${repo} --no-browser --port ${port}`;

export default defineConfig({
  testDir: "e2e",
  use: { baseURL: `http://127.0.0.1:${EMPTY.port}` },
  webServer: [
    {
      // The real CLI, against a throwaway empty repo with a GCP config.
      command: `${emptyRepo(EMPTY.repo)} && ${serve(EMPTY.port, EMPTY.repo)}`,
      url: `http://127.0.0.1:${EMPTY.port}/api/config`,
      timeout: 30_000,
    },
    {
      // The real CLI, against a copy of the golden GCP fixture.
      command: `${gcpRepo(GCP.repo)} && ${serve(GCP.port, GCP.repo)}`,
      url: `http://127.0.0.1:${GCP.port}/api/config`,
      timeout: 30_000,
    },
    {
      command: `${emptyRepo(EDIT_EMPTY.repo)} && ${serve(EDIT_EMPTY.port, EDIT_EMPTY.repo)}`,
      url: `http://127.0.0.1:${EDIT_EMPTY.port}/api/config`,
      timeout: 30_000,
    },
    {
      command: `${gcpRepo(EDIT_GCP.repo)} && ${serve(EDIT_GCP.port, EDIT_GCP.repo)}`,
      url: `http://127.0.0.1:${EDIT_GCP.port}/api/config`,
      timeout: 30_000,
    },
    {
      command: `${gcpRepo(LIVE.repo)} && ${serve(LIVE.port, LIVE.repo)}`,
      url: `http://127.0.0.1:${LIVE.port}/api/config`,
      timeout: 30_000,
    },
  ],
});

export const GCP_URL = `http://127.0.0.1:${GCP.port}`;
export const EDIT_EMPTY_URL = `http://127.0.0.1:${EDIT_EMPTY.port}`;
export const EDIT_EMPTY_REPO = EDIT_EMPTY.repo;
export const EDIT_GCP_URL = `http://127.0.0.1:${EDIT_GCP.port}`;
export const EDIT_GCP_REPO = EDIT_GCP.repo;
export const LIVE_URL = `http://127.0.0.1:${LIVE.port}`;
export const LIVE_REPO = LIVE.repo;

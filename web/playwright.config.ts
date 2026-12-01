import { defineConfig } from "@playwright/test";

const EMPTY = { port: 4399, repo: "test-results/e2e-repo" };
const GCP = { port: 4400, repo: "test-results/e2e-gcp" };

const serve = (port: number, repo: string) =>
  `uv run --project .. common-ground open ${repo} --no-browser --port ${port}`;

export default defineConfig({
  testDir: "e2e",
  use: { baseURL: `http://127.0.0.1:${EMPTY.port}` },
  webServer: [
    {
      // The real CLI, against a throwaway empty repo with a GCP config.
      command: `rm -rf ${EMPTY.repo} && mkdir -p ${EMPTY.repo} && printf 'provider = "gcp"\\n' > ${EMPTY.repo}/common-ground.toml && ${serve(EMPTY.port, EMPTY.repo)}`,
      url: `http://127.0.0.1:${EMPTY.port}/api/config`,
      timeout: 30_000,
    },
    {
      // The real CLI, against a copy of the golden GCP fixture.
      command: `rm -rf ${GCP.repo} && cp -R ../tests/fixtures/gcp_basic ${GCP.repo} && ${serve(GCP.port, GCP.repo)}`,
      url: `http://127.0.0.1:${GCP.port}/api/config`,
      timeout: 30_000,
    },
  ],
});

export const GCP_URL = `http://127.0.0.1:${GCP.port}`;

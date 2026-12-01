import { defineConfig } from "@playwright/test";

const PORT = 4399;
const REPO = "test-results/e2e-repo";

export default defineConfig({
  testDir: "e2e",
  use: { baseURL: `http://127.0.0.1:${PORT}` },
  webServer: {
    // The real CLI, against a throwaway repo with a GCP config.
    command: `rm -rf ${REPO} && mkdir -p ${REPO} && printf 'provider = "gcp"\\n' > ${REPO}/common-ground.toml && uv run --project .. common-ground open ${REPO} --no-browser --port ${PORT}`,
    url: `http://127.0.0.1:${PORT}/api/config`,
    reuseExistingServer: false,
    timeout: 30_000,
  },
});

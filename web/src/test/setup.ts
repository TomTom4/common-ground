import "@testing-library/jest-dom/vitest";

// jsdom lacks these; React Flow and the theme code need them.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver ??= ResizeObserverStub as unknown as typeof ResizeObserver;
window.matchMedia ??= ((query: string) => ({
  matches: false,
  media: query,
  addEventListener() {},
  removeEventListener() {},
})) as unknown as typeof window.matchMedia;

import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";
afterEach(() => cleanup());

// Default: a silent socket, so tests never try a real connection.
class SilentSocket {
  onmessage = null;
  onclose = null;
  close() {}
}
globalThis.WebSocket = SilentSocket as unknown as typeof WebSocket;

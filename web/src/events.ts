import { useEffect, useRef } from "react";

/** Calls `onChange` whenever the server says the graph changed on disk. Reconnects with backoff. */
export function useGraphEvents(onChange: () => void) {
  const callback = useRef(onChange);
  callback.current = onChange;

  useEffect(() => {
    let socket: WebSocket | null = null;
    let retry = 500;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;

    const connect = () => {
      const scheme = location.protocol === "https:" ? "wss" : "ws";
      socket = new WebSocket(`${scheme}://${location.host}/api/events`);
      socket.onmessage = (e) => {
        retry = 500;
        try {
          if (JSON.parse(e.data).type === "graph_changed") callback.current();
        } catch {}
      };
      socket.onclose = () => {
        if (stopped) return;
        timer = setTimeout(connect, retry);
        retry = Math.min(retry * 2, 10_000);
      };
    };
    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      socket?.close();
    };
  }, []);
}

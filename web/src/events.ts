import { useEffect, useRef } from "react";

/** Server pushes: the graph changed on disk, or the agent requests changed. Reconnects with backoff. */
export function useGraphEvents(onChange: () => void, onRequests?: () => void) {
  const callback = useRef(onChange);
  callback.current = onChange;
  const requests = useRef(onRequests);
  requests.current = onRequests;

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
          const type = JSON.parse(e.data).type;
          if (type === "graph_changed") callback.current();
          if (type === "requests_changed") requests.current?.();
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

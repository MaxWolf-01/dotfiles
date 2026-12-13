// The hub's event streams for every hub tab of one browser: a shared worker (bin/container-hub.html, hubStream) that
// holds one EventSource per stream, whatever the number of tabs following it, while any of them lives. A browser opens
// at most six connections to one HTTP/1.1 origin, and a stream holds one for good. A browser with no shared worker
// runs this as a dedicated worker of each tab, which shares nothing but still opens a stalled stream again.
//
// A tab posts {follow: url} for each stream it hears, and {bye: true} as it goes; it hears {url, kind, data, state},
// kind "open", "error" or "message", state the stream's readyState. A tab that follows a stream already open hears it
// open at once, and the "code" event the stream last told (each stream opens with one), as a stream of its own would
// have told it. A stream the browser closed for good (an answer other than a stream, say) opens again on the next
// follow, a tab's reload, for every tab that followed it.

const streams = new Map(); // url -> {source, ports, code, every, timer}

// A clock, since nothing tells of a stream that stalls with its connection open: a hub tells a stream that went quiet
// a keepalive every `every` seconds (bin/container-hub, keepalive), so one that has told nothing for MISSED of them,
// or has not opened again by then, is opened again, and every tab following it hears it drop and open, and reads
// again what it missed. A stream that has told no keepalive yet, of a hub too old to send one, has no clock.
const MISSED = 3;

function connected(port) {
  port.onmessage = ({ data }) => {
    if (data.bye) return streams.forEach((s) => s.ports.delete(port));
    const was = streams.get(data.follow);
    const s = was && was.source.readyState !== EventSource.CLOSED ? was : open(data.follow, was?.ports, was?.every);
    s.ports.add(port);
    if (s.source.readyState !== EventSource.OPEN) return;
    port.postMessage({ url: data.follow, kind: "open", state: EventSource.OPEN });
    if (s.code) port.postMessage({ url: data.follow, kind: "message", data: s.code, state: EventSource.OPEN });
  };
}
if ("onconnect" in self) onconnect = (e) => connected(e.ports[0]);
else connected(self);

function open(url, ports = new Set(), every = null) {
  const s = { source: new EventSource(url), ports, code: null, every, timer: null };
  const tell = (kind, data) => s.ports.forEach((p) => p.postMessage({ url, kind, data, state: s.source.readyState }));
  const heard = () => {
    clearTimeout(s.timer);
    if (s.every) s.timer = setTimeout(stalled, s.every * MISSED * 1000);
  };
  const stalled = () => {
    s.source.close();
    tell("error");
    open(url, s.ports, s.every);
  };
  s.source.onopen = () => {
    heard();
    tell("open");
  };
  s.source.onerror = () => {
    if (s.source.readyState === EventSource.CLOSED) clearTimeout(s.timer);
    tell("error");
  };
  s.source.onmessage = (e) => {
    heard();
    if (JSON.parse(e.data).type === "code") s.code = e.data;
    tell("message", e.data);
  };
  s.source.addEventListener("keepalive", (e) => {
    s.every = JSON.parse(e.data).every;
    heard();
  });
  heard(); // a stream opened again that never opens is opened again too
  streams.set(url, s);
  return s;
}

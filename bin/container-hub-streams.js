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

const streams = new Map(); // url -> {source, ports, code, timer}

// A clock, since nothing tells of a stream that stalls with its connection open: the hub that serves this sends a
// stream that went quiet a keepalive every EVERY seconds (its --keepalive), a peer's through its relay included, so a
// stream that has told nothing for MISSED of them, or has not opened by then, is opened anew, and every tab following
// it hears it drop and open, and reads again what it missed. So is one the browser closed for good.
const EVERY = +"__KEEPALIVE__";
const MISSED = 3;

function connected(port) {
  port.onmessage = ({ data }) => {
    if (data.bye) return streams.forEach((s) => s.ports.delete(port));
    const was = streams.get(data.follow);
    const s = was && was.source.readyState !== EventSource.CLOSED ? was : open(data.follow, was?.ports);
    s.ports.add(port);
    if (s.source.readyState !== EventSource.OPEN) return;
    port.postMessage({ url: data.follow, kind: "open", state: EventSource.OPEN });
    if (s.code) port.postMessage({ url: data.follow, kind: "message", data: s.code, state: EventSource.OPEN });
  };
}
if ("onconnect" in self) onconnect = (e) => connected(e.ports[0]);
else connected(self);

// A stream opened anew retires the one it replaces, which never tells or opens anything again.
function open(url, ports = new Set()) {
  streams.get(url)?.retire();
  const s = { source: new EventSource(url), ports, code: null, timer: null };
  const live = () => streams.get(url) === s;
  s.retire = () => {
    clearTimeout(s.timer);
    s.source.close();
  };
  const tell = (kind, data) => live() && s.ports.forEach((p) => p.postMessage({ url, kind, data, state: s.source.readyState }));
  const heard = () => {
    clearTimeout(s.timer);
    if (live()) s.timer = setTimeout(stalled, EVERY * MISSED * 1000);
  };
  const stalled = () => {
    s.source.close();
    tell("error");
    open(url, s.ports);
  };
  s.source.onopen = () => {
    heard();
    tell("open");
  };
  s.source.onerror = () => tell("error");
  s.source.onmessage = (e) => {
    heard();
    if (JSON.parse(e.data).type === "code") s.code = e.data;
    tell("message", e.data);
  };
  s.source.addEventListener("keepalive", heard);
  streams.set(url, s);
  heard(); // from its start, so one that never connects is opened anew too
  return s;
}

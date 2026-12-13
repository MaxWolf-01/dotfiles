// The hub's event streams for every hub tab of one browser: a shared worker (bin/container-hub.html, hubStream) that
// holds one EventSource per stream, whatever the number of tabs following it, while any of them lives. A browser opens
// at most six connections to one HTTP/1.1 origin, and a stream holds one for good.
//
// A tab posts {follow: url} for each stream it hears, and {bye: true} as it goes; it hears {url, kind, data, state},
// kind "open", "error" or "message", state the stream's readyState. A tab that follows a stream already open hears it
// open at once, and the "code" event the stream last told (each stream opens with one), as a stream of its own would
// have told it. A stream the browser closed for good (an answer other than a stream, say) opens again on the next
// follow, a tab's reload, for every tab that followed it.

const streams = new Map(); // url -> {source, ports, code}

onconnect = (e) => {
  const port = e.ports[0];
  port.onmessage = ({ data }) => {
    if (data.bye) return streams.forEach((s) => s.ports.delete(port));
    const was = streams.get(data.follow);
    const s = was && was.source.readyState !== EventSource.CLOSED ? was : open(data.follow, was?.ports);
    s.ports.add(port);
    if (s.source.readyState !== EventSource.OPEN) return;
    port.postMessage({ url: data.follow, kind: "open", state: EventSource.OPEN });
    if (s.code) port.postMessage({ url: data.follow, kind: "message", data: s.code, state: EventSource.OPEN });
  };
};

function open(url, ports = new Set()) {
  const s = { source: new EventSource(url), ports, code: null };
  const tell = (kind, data) => s.ports.forEach((p) => p.postMessage({ url, kind, data, state: s.source.readyState }));
  s.source.onopen = () => tell("open");
  s.source.onerror = () => tell("error");
  s.source.onmessage = (e) => {
    if (JSON.parse(e.data).type === "code") s.code = e.data;
    tell("message", e.data);
  };
  streams.set(url, s);
  return s;
}

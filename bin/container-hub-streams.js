// The hub's event streams for every hub tab of one browser: a shared worker (bin/container-hub.html, hubStream) that
// holds one EventSource per stream, whatever the number of tabs following it, while any of them lives. A browser opens
// at most six connections to one HTTP/1.1 origin, and a stream holds one for good.
//
// A tab posts {follow: url} for each stream it hears, and {bye: true} as it goes; it hears {url, kind, data, state},
// kind "open", "error" or "message", state the stream's readyState. A tab that follows a stream already open hears it
// open at once, and the "code" event the stream last told (each stream opens with one); one that follows a stream
// whose connection failed last hears that. So it hears what a stream of its own would have told it.

const streams = new Map(); // url -> {source, ports, last, code}

onconnect = (e) => {
  const port = e.ports[0];
  port.onmessage = ({ data }) => {
    if (data.bye) return streams.forEach((s) => s.ports.delete(port));
    const s = streams.get(data.follow) ?? open(data.follow);
    s.ports.add(port);
    const state = s.source.readyState;
    if (s.last) port.postMessage({ url: data.follow, kind: s.last, state });
    if (s.last === "open" && s.code) port.postMessage({ url: data.follow, kind: "message", data: s.code, state });
  };
};

function open(url) {
  const s = { source: new EventSource(url), ports: new Set(), last: null, code: null };
  const tell = (kind, data) => s.ports.forEach((p) => p.postMessage({ url, kind, data, state: s.source.readyState }));
  s.source.onopen = () => tell((s.last = "open"));
  s.source.onerror = () => tell((s.last = "error"));
  s.source.onmessage = (e) => {
    if (JSON.parse(e.data).type === "code") s.code = e.data;
    tell("message", e.data);
  };
  streams.set(url, s);
  return s;
}

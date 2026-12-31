// The command channel bin/tabs reaches Firefox through: a Unix socket at
// ~/.local/state/tabs/firefox/socket, mode 0600, that takes one JSON request
// line per connection and answers with one JSON line.
//
// Firefox runs this at startup with full privileges (autoconfig, appended to
// mozilla.cfg by the Nix wrapper). Everything is caught: an exception escaping
// here would put up an error dialog at every launch, and stop the scripts
// appended after this one.
(function tabs() {
  try {
    const { classes: Cc, interfaces: Ci, utils: Cu } = Components;
    Cu.importGlobalProperties(["TextDecoder"]);
    const { NetUtil } = ChromeUtils.importESModule("resource://gre/modules/NetUtil.sys.mjs");
    const home = Services.dirsvc.get("Home", Ci.nsIFile).path;

    // A tab's browser carries its permanentKey across a move to another
    // window and across an unload (Tabbrowser swaps it with the docshell), so
    // an id keyed on it lives as long as the tab does. The count goes on from
    // the last start's, so an id from before a restart names no tab after it.
    const ids = new WeakMap();
    const LAST_ID = "firefox-tabs.last-id";
    let lastId = Services.prefs.getIntPref(LAST_ID, 0);
    const idOf = (tab) => {
      const key = tab.linkedBrowser.permanentKey;
      if (!ids.has(key)) ids.set(key, ++lastId);
      return ids.get(key);
    };

    const windows = () => [...Services.wm.getEnumerator("navigator:browser")].filter((w) => w.gBrowser && !w.closed);
    const windowId = (w) => w.docShell.outerWindowID;
    const openTabs = (w) => w.gBrowser.tabs.filter((tab) => !tab.closing);

    function describe(w, tab) {
      return {
        id: idOf(tab),
        window: windowId(w),
        index: tab.index,
        title: tab.label,
        url: tab.linkedBrowser.currentURI?.spec ?? "",
        pinned: tab.pinned,
        unloaded: !tab.linkedPanel || tab.hasAttribute("pending"),
        selected: tab.selected,
        group: tab.group?.label ?? null,
        lastAccessed: tab.lastAccessed,
      };
    }

    function list() {
      return windows().flatMap((w) => openTabs(w).map((tab) => describe(w, tab)));
    }

    // Every id the request names, as [window, tab]; refuses the request
    // whole when one names no open tab, so nothing acts on a partial set.
    function resolve(wanted) {
      if (!Array.isArray(wanted) || !wanted.length) throw new Error("no tab ids given");
      const found = new Map();
      for (const w of windows()) for (const tab of openTabs(w)) found.set(idOf(tab), [w, tab]);
      const missing = wanted.filter((id) => !found.has(id));
      if (missing.length) throw Object.assign(new Error(`no open tab has id ${missing.join(", ")}`), { missing });
      return wanted.map((id) => found.get(id));
    }

    const byWindow = (pairs) => {
      const map = new Map();
      for (const [w, tab] of pairs) map.set(w, [...(map.get(w) ?? []), tab]);
      return map;
    };

    // A new window takes the first tab once it has started; the others are
    // adopted just before that, as Tabbrowser's own replaceTabsWithWindow
    // does, so they keep the order they were named in.
    function moveToNewWindow([[w, first], ...rest]) {
      const into = w.gBrowser.replaceTabWithWindow(first, { replaceLastTab: true });
      into.addEventListener(
        "before-initial-tab-adopted",
        () => rest.forEach(([, tab], i) => into.gBrowser.adoptTab(tab, { tabIndex: i + 1 })),
        { once: true },
      );
      return new Promise((done) =>
        Services.obs.addObserver(function started(subject) {
          if (subject !== into) return;
          Services.obs.removeObserver(started, "browser-delayed-startup-finished");
          done({ window: windowId(into) });
        }, "browser-delayed-startup-finished"),
      );
    }

    function move(pairs, target) {
      if (target === "new") return moveToNewWindow(pairs);
      const into = windows().find((w) => windowId(w) === target);
      if (!into) throw new Error(`no window has id ${target}`);
      for (const [w, tab] of pairs) {
        if (w === into) into.gBrowser.moveTabToEnd(tab);
        else into.gBrowser.adoptTab(tab, { tabIndex: into.gBrowser.tabs.length });
      }
      return { window: windowId(into) };
    }

    const commands = {
      list: () => ({ tabs: list() }),
      close({ ids }) {
        for (const [w, tabs] of byWindow(resolve(ids))) w.gBrowser.removeTabs(tabs, { animate: false, skipGroupCheck: true });
        return {};
      },
      // With a url, the tab goes there first, its history as it was; the hub key sends one that differs in its fragment alone.
      async focus({ ids, url }) {
        const [[w, tab]] = resolve(ids);
        const restored = tab.hasAttribute("pending") && new Promise((done) => tab.addEventListener("SSTabRestored", done, { once: true }));
        w.gBrowser.selectedTab = tab;
        if (url) {
          await restored; // which would go over an address given before it
          tab.linkedBrowser.loadURI(Services.io.newURI(url), {
            triggeringPrincipal: Services.scriptSecurityManager.getSystemPrincipal(),
            loadFlags: Ci.nsIWebNavigation.LOAD_FLAGS_REPLACE_HISTORY,
          });
        }
        w.focus();
        return {};
      },
      move: ({ ids, window }) => move(resolve(ids), window),
      group({ ids, name }) {
        const groups = byWindow(resolve(ids));
        if (groups.size > 1) throw new Error("the tabs are in different windows: move them into one first");
        const [[w, tabs]] = groups;
        w.gBrowser.addTabGroup(tabs, { label: name, insertBefore: tabs[0] });
        return {};
      },
      async unload({ ids }) {
        for (const [w, tabs] of byWindow(resolve(ids))) await w.gBrowser.explicitUnloadTabs(tabs);
        return {};
      },
    };

    // Run from a window's timer, so the command is the outermost script on
    // the stack, as it is when a click runs it. Called straight from a socket
    // callback, the mutation observers Tabbrowser relies on run in the middle
    // of it (a new tab group, still empty, removes itself), and run inside a
    // microtask, its nested event loops never settle (closing a whole group).
    const fromTimer = (run) =>
      new Promise((done, failed) =>
        windows()[0].setTimeout(() => {
          try {
            Promise.resolve(run()).then(done, failed);
          } catch (e) {
            failed(e);
          }
        }, 0),
      );

    async function answer(line) {
      try {
        const request = JSON.parse(line);
        const run = commands[request.cmd];
        if (!run) throw new Error(`unknown command ${JSON.stringify(request.cmd)}`);
        // With no window open, no tab is open for a command to act on.
        const result = await (windows().length ? fromTimer(() => run(request)) : run(request));
        if (lastId !== Services.prefs.getIntPref(LAST_ID, 0)) {
          Services.prefs.setIntPref(LAST_ID, lastId);
          Services.prefs.savePrefFile(null); // before the reply hands the new ids out
        }
        return { ok: true, ...result };
      } catch (e) {
        return { ok: false, error: String(e.message ?? e), ...(e.missing ? { missing: e.missing } : {}) };
      }
    }

    function serve(transport) {
      const input = transport.openInputStream(0, 0, 0);
      const output = transport.openOutputStream(0, 0, 0);
      let bytes = "";
      let answered = false;
      const pump = Cc["@mozilla.org/network/input-stream-pump;1"].createInstance(Ci.nsIInputStreamPump);
      // The input closes when the client hangs up, the output once the reply
      // is copied into it. Closing the transport, or cancelling the pump,
      // drops a reply not yet sent.
      pump.init(input, 0, 0, true);
      pump.asyncRead({
        onStartRequest() {},
        onDataAvailable(request, stream, offset, count) {
          bytes += NetUtil.readInputStreamToString(stream, count);
          const end = bytes.indexOf("\n");
          if (answered || end < 0) return;
          answered = true;
          const line = new TextDecoder().decode(Uint8Array.from(bytes.slice(0, end), (c) => c.charCodeAt(0)));
          answer(line).then((reply) => {
            const out = Cc["@mozilla.org/io/string-input-stream;1"].createInstance(Ci.nsIStringInputStream);
            out.setUTF8Data(JSON.stringify(reply) + "\n");
            NetUtil.asyncCopy(out, output);
          });
        },
        onStopRequest() {},
      });
    }

    const socket = Cc["@mozilla.org/file/local;1"].createInstance(Ci.nsIFile);
    socket.initWithPath(home + "/.local/state/tabs/firefox");
    if (!socket.exists()) socket.create(Ci.nsIFile.DIRECTORY_TYPE, 0o700);
    socket.permissions = 0o700; // firejail's mkdir may have made it, with a mode of its own
    socket.append("socket");
    if (socket.exists()) socket.remove(false); // left by the Firefox before this one
    const server = Cc["@mozilla.org/network/server-socket;1"].createInstance(Ci.nsIServerSocket);
    server.initWithFilename(socket, 0o600, -1);
    server.asyncListen({ onSocketAccepted: (_, transport) => serve(transport), onStopListening() {} });
    globalThis.tabsServer = server;
  } catch (e) {}
})();

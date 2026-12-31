// Brave's and Chromium's side of bin/tabs. The browser starts host.py as this
// extension's native messaging host, on a pipe only the two of them hold; the
// host serves bin/tabs on a Unix socket of mode 0600 and passes each request
// on as {seq, request}, answered here as {seq, reply}, the reply shaped as
// desktop/tabs-firefox.js shapes its own.

// Chromium's own tab ids start again from scratch with every launch, so an id
// of its own would name another tab after a restart. Ours count on from the
// last launch's, kept in local storage, and a tab Chromium swaps for another
// (onReplaced) keeps its. Which tab holds which id is kept in session storage,
// which lasts as long as the browser does: Chromium stops and restarts this
// service worker whenever its port to the host closes.
let ids = {};
let lastId = 0;
const ready = Promise.all([chrome.storage.local.get({ lastId: 0 }), chrome.storage.session.get({ ids: {} })]).then(
  ([local, session]) => {
    lastId = local.lastId;
    ids = session.ids;
  },
);
const save = () => Promise.all([chrome.storage.local.set({ lastId }), chrome.storage.session.set({ ids })]);
const idOf = (tab) => (ids[tab.id] ??= ++lastId);
chrome.tabs.onReplaced.addListener(async (added, removed) => {
  await ready;
  if (removed in ids) ids[added] = ids[removed];
  delete ids[removed];
  await save();
});
chrome.tabs.onRemoved.addListener(async (tab) => {
  await ready;
  delete ids[tab];
  await save();
});

const normalTabs = () => chrome.tabs.query({ windowType: "normal" });

async function describe(tab) {
  const group = tab.groupId === chrome.tabGroups.TAB_GROUP_ID_NONE ? null : await chrome.tabGroups.get(tab.groupId);
  return {
    id: idOf(tab),
    window: tab.windowId,
    index: tab.index,
    title: tab.title ?? "",
    url: tab.url || tab.pendingUrl || "",
    pinned: tab.pinned,
    unloaded: tab.discarded,
    selected: tab.active,
    group: group ? group.title ?? "" : null,
    lastAccessed: Math.round(tab.lastAccessed ?? 0),
  };
}

// Every id the request names, as Chromium's tab; refuses the request whole
// when one names no open tab, so nothing acts on a partial set.
async function resolve(wanted) {
  if (!Array.isArray(wanted) || !wanted.length) throw new Error("no tab ids given");
  const found = new Map((await normalTabs()).map((tab) => [idOf(tab), tab]));
  const missing = wanted.filter((id) => !found.has(id));
  if (missing.length) throw Object.assign(new Error(`no open tab has id ${missing.join(", ")}`), { missing });
  return wanted.map((id) => found.get(id));
}

async function move(tabs, target) {
  let into = target;
  let rest = tabs;
  if (target === "new") {
    into = (await chrome.windows.create({ tabId: tabs[0].id })).id;
    rest = tabs.slice(1);
  } else {
    try {
      await chrome.windows.get(target);
    } catch {
      throw new Error(`no window has id ${target}`);
    }
  }
  if (rest.length) await chrome.tabs.move(rest.map((tab) => tab.id), { windowId: into, index: -1 });
  return { window: into };
}

const commands = {
  list: async () => ({ tabs: await Promise.all((await normalTabs()).map(describe)) }),
  async close({ ids }) {
    await chrome.tabs.remove((await resolve(ids)).map((tab) => tab.id));
    return {};
  },
  // With a url, the tab goes there, as a new history entry: Chromium lets an extension replace none.
  async focus({ ids, url }) {
    const [tab] = await resolve(ids);
    await chrome.tabs.update(tab.id, { active: true, ...(url && { url }) });
    await chrome.windows.update(tab.windowId, { focused: true });
    return {};
  },
  move: async ({ ids, window }) => move(await resolve(ids), window),
  async group({ ids, name }) {
    const tabs = await resolve(ids);
    if (new Set(tabs.map((tab) => tab.windowId)).size > 1) {
      throw new Error("the tabs are in different windows: move them into one first");
    }
    const group = await chrome.tabs.group({ tabIds: tabs.map((tab) => tab.id) });
    await chrome.tabGroups.update(group, { title: name });
    return {};
  },
  async unload({ ids }) {
    const tabs = await resolve(ids);
    // Chromium refuses to discard the tab a window shows.
    if (tabs.some((tab) => tab.active)) throw new Error("a selected tab cannot be unloaded: select another in its window first");
    for (const tab of tabs) if (!tab.discarded) await chrome.tabs.discard(tab.id);
    return {};
  },
};

async function answer(request) {
  try {
    const run = commands[request.cmd];
    if (!run) throw new Error(`unknown command ${JSON.stringify(request.cmd)}`);
    await ready;
    const before = lastId;
    const result = await run(request);
    if (lastId !== before) await save(); // before the reply hands the new ids out
    return { ok: true, ...result };
  } catch (e) {
    return { ok: false, error: String(e.message ?? e), ...(e.missing ? { missing: e.missing } : {}) };
  }
}

// A host that exits (it crashed, or another profile's host already serves the
// socket) says nothing of when one could serve again, so the port is opened
// again after a wait that doubles from a second up to ten minutes, and starts
// from a second again once a host answers.
let wait = 1000;
function connect() {
  const host = chrome.runtime.connectNative("dev.mwolf.tabs");
  host.onMessage.addListener(async ({ seq, request }) => {
    wait = 1000;
    host.postMessage({ seq, reply: await answer(request) });
  });
  host.onDisconnect.addListener(() => {
    setTimeout(connect, wait);
    wait = Math.min(2 * wait, 600_000);
  });
}
connect();

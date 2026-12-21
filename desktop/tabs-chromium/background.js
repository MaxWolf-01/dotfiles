// Brave's and Chromium's side of bin/tabs. The browser starts host.py as this
// extension's native messaging host, on a pipe only the two of them hold; the
// host serves bin/tabs on a Unix socket of mode 0600 and passes each request
// on as {seq, request}, answered here as {seq, reply}, the reply shaped as
// desktop/tabs-firefox.js shapes its own.
//
// A port to a native host keeps the service worker running for as long as it
// stays open, so the ids below live as long as the browser does.

// Chromium's own tab ids start again from scratch with every launch, so an id
// of its own would name another tab after a restart. Ours count on from the
// last launch's, and a tab Chromium swaps for another (onReplaced) keeps its.
const ids = new Map();
let lastId = 0;
const idOf = (tab) => {
  if (!ids.has(tab.id)) ids.set(tab.id, ++lastId);
  return ids.get(tab.id);
};
chrome.tabs.onReplaced.addListener((added, removed) => {
  if (ids.has(removed)) ids.set(added, ids.get(removed));
  ids.delete(removed);
});
chrome.tabs.onRemoved.addListener((tab) => ids.delete(tab));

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
  async focus({ ids }) {
    const [tab] = await resolve(ids);
    await chrome.tabs.update(tab.id, { active: true });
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
    const before = lastId;
    const result = await run(request);
    if (lastId !== before) await chrome.storage.local.set({ lastId }); // before the reply hands the new ids out
    return { ok: true, ...result };
  } catch (e) {
    return { ok: false, error: String(e.message ?? e), ...(e.missing ? { missing: e.missing } : {}) };
  }
}

chrome.storage.local.get({ lastId: 0 }).then((stored) => {
  lastId = stored.lastId;
  const host = chrome.runtime.connectNative("dev.mwolf.tabs");
  host.onMessage.addListener(async ({ seq, request }) => host.postMessage({ seq, reply: await answer(request) }));
});

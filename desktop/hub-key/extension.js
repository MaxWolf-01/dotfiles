// The container hub's list of what waits on max, from any window: Press shows it in the hub's tab, a new one only where no
// browser has any, and in front of it puts it away. Put away, by the key or in the page, the window and the tab he was in
// come back. A window he turned to meanwhile, or something he went on to from the list, keeps him there.
// Open brings the same tab forward at a page of the hub's, for good (desktop/ask-card, desktop/drain-battery).
//
// It finds the tab over the sockets of bin/tabs, and hears from the hub how the list was closed (`container-hub --help`,
// POST /api/queue/away). A browser on Wayland may not raise its own window, so the shell does that.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Soup from 'gi://Soup?version=3.0';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const STATE = GLib.build_filenamev([GLib.get_home_dir(), '.local', 'state']);
const HUB_SOCKET = GLib.getenv('CONTAINER_HUB_SOCKET') || GLib.build_filenamev([STATE, 'container-hub', 'hub.sock']);
const BROWSERS = ['firefox', 'brave', 'chromium'];
const BUS_NAME = 'dev.mwolf.HubKey';
const INTERFACE = `<node><interface name="${BUS_NAME}">
    <!-- Where the hub's tab may be, each an origin; a new one opens at the first. -->
    <method name="Press"><arg name="origins" type="as" direction="in"/></method>
    <!-- path: the page's address after the origin, as /u/<session>, or what the tab shows over the page it is at, as #drain. -->
    <method name="Open"><arg name="origins" type="as" direction="in"/><arg name="path" type="s" direction="in"/></method>
</interface></node>`;
// The <title> of the hub's tab, which a browser puts before its own name in the window's.
const TITLE = 'hub';
// A browser that starts, and restores its windows first, takes this long at most.
const RAISE_S = 30;
// A browser that hangs is given up on after this long, so that the next press can try again.
const ANSWER_S = 10;

Gio._promisify(Gio.SocketClient.prototype, 'connect_async');
Gio._promisify(Gio.OutputStream.prototype, 'write_all_async');
Gio._promisify(Gio.DataInputStream.prototype, 'read_line_async');
Gio._promisify(Soup.Session.prototype, 'send_async');

const windows = () => global.get_window_actors().map(actor => actor.meta_window);
const isBrowser = window => /firefox|brave|chrom/i.test(window?.wm_class ?? '') && window.title;
const showsHub = window => isBrowser(window) && window.title.startsWith(`${TITLE} `);
const lastUsed = (a, b) => b.lastAccessed - a.lastAccessed;

class HubKey {
    constructor() {
        this._ended = new Gio.Cancellable();
        // What the list goes back to: {window, tab, hub, heard}, `hub` the hub's window and `heard` ending the wait for the
        // hub's word. Null where the key brought nothing forward.
        this._before = null;
        this._endWait = null;
        global.display.connectObject('notify::focus-window', () => {
            // A dialog of the hub's window, as its file chooser, is still the hub.
            const now = global.display.focus_window?.find_root_ancestor();
            if (now && this._before?.hub && now !== this._before.hub)
                this._forget();
        }, this);
    }

    press(origins) {
        return this._alone(() => this._press(origins));
    }

    open(origins, path) {
        return this._alone(() => this._open(origins, path));
    }

    // A key or a click that comes while one is under way does nothing: it would find no tab yet, and open a second.
    async _alone(act) {
        if (this._acting)
            return;
        this._acting = true;
        try {
            await act();
        } finally {
            this._acting = false;
        }
    }

    async _press(origins) {
        const from = global.display.focus_window;
        const tabs = await openTabs(this._ended);
        const hub = hubTab(tabs, origins);
        if (hub?.selected && from && showsHub(from)) {
            await ask(hub.browser, {cmd: 'focus', ids: [hub.id], url: at(hub.url, '#waiting-toggle')}, this._ended);
            return;
        }
        this._forget();
        const heard = new Gio.Cancellable();
        // The tab the hub's will hide: a new one opens in the browser window he is in.
        const hidden = tabs.filter(tab => tab.selected && (hub ? tab.browser === hub.browser && tab.window === hub.window
            : isBrowser(from) && from.title.startsWith(tab.title))).sort(lastUsed)[0];
        const before = this._before = {window: from, tab: hidden === hub ? null : hidden, hub: null, heard};
        this._listen(before).catch(logUnlessCancelled);
        before.hub = await this._raise(hub, hub ? at(hub.url, '#waiting') : `${origins[0]}/#waiting`);
    }

    async _open(origins, path) {
        const hub = hubTab(await openTabs(this._ended), origins);
        this._forget();
        await this._raise(hub, hub && path.startsWith('#') ? at(hub.url, path) : `${hub ? originOf(hub, origins) : origins[0]}/${path.replace(/^\//, '')}`);
    }

    // The hub's tab at this address, in front; a new one where there is none. Gives its window.
    async _raise(hub, url) {
        // The tab comes to the front of its window before that has the title waited for.
        const raised = this._shown();
        raised.catch(() => {}); // thrown where it is waited for, unless the browser refused first
        if (hub)
            await ask(hub.browser, {cmd: 'focus', ids: [hub.id], url}, this._ended);
        else
            Gio.AppInfo.launch_default_for_uri(url, global.create_app_launch_context(0, -1));
        const window = await raised;
        Main.activateWindow(window);
        return window;
    }

    // What the hub says of the list, until it says how it was closed.
    async _listen(before) {
        const session = new Soup.Session({remote_connectable: Gio.UnixSocketAddress.new(HUB_SOCKET), timeout: 0});
        const events = new Gio.DataInputStream({base_stream: await session.send_async(
            Soup.Message.new('GET', 'http://localhost/events/pages'), GLib.PRIORITY_DEFAULT, before.heard)});
        for (;;) {
            const [bytes] = await events.read_line_async(GLib.PRIORITY_DEFAULT, before.heard);
            if (bytes === null)
                return;
            const line = new TextDecoder().decode(bytes);
            const event = line.startsWith('data: ') ? JSON.parse(line.slice(6)) : {};
            if (event.type !== 'queue-away')
                continue;
            this._forget();
            if (event.back)
                await this._goBack(before);
            return;
        }
    }

    async _goBack({window, tab}) {
        // Before the window: selecting a tab asks for its window's focus.
        if (tab)
            await ask(tab.browser, {cmd: 'focus', ids: [tab.id]}, this._ended).catch(logUnlessCancelled);
        if (window && windows().includes(window))
            Main.activateWindow(window);
    }

    // The window whose front tab is the hub's, the last used of several, once there is one.
    _shown() {
        return new Promise((found, failed) => {
            const watched = new Set(), owner = {};
            const end = (settle, what) => {
                [global.display, ...watched].forEach(object => object.disconnectObject(owner));
                GLib.source_remove(deadline);
                this._endWait = null;
                settle(what);
            };
            const look = () => {
                const [window] = windows().filter(showsHub).sort((a, b) => b.user_time - a.user_time);
                if (window)
                    end(found, window);
            };
            const watch = window => {
                watched.add(window);
                window.connectObject('notify::title', look, 'unmanaged', () => watched.delete(window), owner);
            };
            const deadline = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, RAISE_S, () => {
                end(failed, new Error(`no browser showed the hub's tab within ${RAISE_S} s`));
                return GLib.SOURCE_REMOVE;
            });
            this._endWait = () => end(failed, new Gio.IOErrorEnum({code: Gio.IOErrorEnum.CANCELLED, message: 'disabled'}));
            global.display.connectObject('window-created', (_, window) => { watch(window); look(); }, owner);
            windows().forEach(watch);
            look();
        });
    }

    _forget() {
        this._before?.heard.cancel();
        this._before = null;
    }

    destroy() {
        global.display.disconnectObject(this);
        this._forget();
        this._endWait?.();
        this._ended.cancel();
    }
}

const originOf = (tab, origins) => origins.find(o => tab.url.startsWith(`${o}/`));

// The hub's tab he used last, if there is any.
const hubTab = (tabs, origins) => tabs.filter(tab => isHub(tab, origins)).sort(lastUsed)[0];

function isHub(tab, origins) {
    const origin = originOf(tab, origins);
    return origin !== undefined && /^\/(u\/[^?#]*)?([?#]|$)/.test(tab.url.slice(origin.length));
}

const at = (url, fragment) => url.split('#')[0] + fragment;

async function openTabs(cancellable) {
    const lists = await Promise.all(BROWSERS.map(async browser => {
        const {tabs} = await ask(browser, {cmd: 'list'}, cancellable, {tabs: []});
        return tabs.map(tab => ({...tab, browser}));
    }));
    return lists.flat();
}

// A browser's answer to one request, as bin/tabs asks it; `closed` where it does not run.
async function ask(browser, request, cancellable, closed = null) {
    const socket = GLib.build_filenamev([STATE, 'tabs', browser, 'socket']);
    let connection;
    try {
        connection = await new Gio.SocketClient({timeout: ANSWER_S}).connect_async(Gio.UnixSocketAddress.new(socket), cancellable);
    } catch (e) {
        if (closed && !e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
            return closed;
        throw e;
    }
    try {
        await connection.output_stream.write_all_async(new TextEncoder().encode(`${JSON.stringify(request)}\n`),
            GLib.PRIORITY_DEFAULT, cancellable);
        const [bytes] = await new Gio.DataInputStream({base_stream: connection.input_stream})
            .read_line_async(GLib.PRIORITY_DEFAULT, cancellable);
        const answer = JSON.parse(new TextDecoder().decode(bytes));
        if (!answer.ok)
            throw new Error(`${browser}: ${answer.error}`);
        return answer;
    } finally {
        connection.close(null);
    }
}

function logUnlessCancelled(e) {
    if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
        logError(e, 'hub-key');
}

export default class HubKeyExtension extends Extension {
    enable() {
        this._key = new HubKey();
        const told = e => {
            if (e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                return;
            logError(e, 'hub-key');
            Main.notify('The hub did not come forward', e.message);
        };
        this._bus = Gio.DBusExportedObject.wrapJSObject(INTERFACE, {
            Press: origins => { this._key.press(origins).catch(told); },
            Open: (origins, path) => { this._key.open(origins, path).catch(told); },
        });
        this._bus.export(Gio.DBus.session, '/dev/mwolf/HubKey');
        this._name = Gio.bus_own_name_on_connection(Gio.DBus.session, BUS_NAME, Gio.BusNameOwnerFlags.NONE, null, null);
    }

    disable() {
        Gio.bus_unown_name(this._name);
        this._bus.unexport();
        this._bus = null;
        this._key.destroy();
        this._key = null;
    }
}

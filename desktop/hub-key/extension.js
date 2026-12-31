// The container hub's list of what waits on max, from any window: Press shows it in the hub's tab, a new one only where no
// browser has any, and in front of it puts it away. Put away, by the key or in the page, the window and the tab he was in
// come back. A window he turned to meanwhile, or something he went on to from the list, keeps him there.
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
</interface></node>`;
// The <title> of the hub's tab, which a browser puts before its own name in the window's.
const TITLE = 'hub';
// A browser that starts, and restores its windows first, takes this long at most.
const RAISE_S = 30;

Gio._promisify(Gio.SocketClient.prototype, 'connect_async');
Gio._promisify(Gio.OutputStream.prototype, 'write_all_async');
Gio._promisify(Gio.DataInputStream.prototype, 'read_line_async');
Gio._promisify(Soup.Session.prototype, 'send_async');

const windows = () => global.get_window_actors().map(actor => actor.meta_window);
const showsHub = window => window.title?.startsWith(`${TITLE} `) && /firefox|brave|chrom/i.test(window.wm_class ?? '');

class HubKey {
    constructor() {
        this._ended = new Gio.Cancellable();
        // What the list goes back to: {window, tab, hub, heard}, `hub` the hub's window and `heard` ending the wait for the
        // hub's word. Null where the key brought nothing forward.
        this._before = null;
        this._focus = global.display.connect('notify::focus-window', () => {
            const now = global.display.focus_window;
            if (now && this._before?.hub && now !== this._before.hub)
                this._forget();
        });
    }

    async press(origins) {
        if (this._pressing)
            return;
        this._pressing = true;
        try {
            await this._press(origins);
        } finally {
            this._pressing = false;
        }
    }

    async _press(origins) {
        const from = global.display.focus_window;
        const tabs = await openTabs(this._ended);
        const hub = tabs.filter(tab => isHub(tab, origins)).sort((a, b) => b.lastAccessed - a.lastAccessed)[0];
        if (hub?.selected && from && showsHub(from)) {
            await ask(hub.browser, {cmd: 'focus', ids: [hub.id], url: at(hub.url, '#waiting-toggle')}, this._ended);
            return;
        }
        this._forget();
        const heard = new Gio.Cancellable();
        const beside = hub && tabs.find(tab => tab.browser === hub.browser && tab.window === hub.window && tab.selected);
        const before = this._before = {window: from, tab: beside?.id === hub?.id ? null : beside, hub: null, heard};
        this._listen(before).catch(logUnlessCancelled);
        // The tab comes to the front of its window before that has the title waited for.
        const raised = shown(this._ended);
        raised.catch(() => {}); // thrown where it is waited for, unless the browser refused first
        if (hub)
            await ask(hub.browser, {cmd: 'focus', ids: [hub.id], url: at(hub.url, '#waiting')}, this._ended);
        else
            Gio.AppInfo.launch_default_for_uri(`${origins[0]}/#waiting`, global.create_app_launch_context(0, -1));
        const window = await raised;
        Main.activateWindow(window);
        before.hub = window;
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

    _forget() {
        this._before?.heard.cancel();
        this._before = null;
    }

    destroy() {
        global.display.disconnect(this._focus);
        this._forget();
        this._ended.cancel();
    }
}

// The window whose front tab is the hub's, the last used of several, once there is one.
function shown(cancellable) {
    return new Promise((found, failed) => {
        const watched = new Map();
        let created = 0, cancelled = 0, deadline = 0;
        const end = (settle, what) => {
            watched.forEach((id, window) => window.disconnect(id));
            global.display.disconnect(created);
            GLib.source_remove(deadline);
            // From outside the handler, which disconnecting waits for.
            GLib.idle_add(GLib.PRIORITY_DEFAULT, () => { cancellable.disconnect(cancelled); return GLib.SOURCE_REMOVE; });
            settle(what);
        };
        const look = () => {
            const [window] = windows().filter(showsHub).sort((a, b) => b.user_time - a.user_time);
            if (window)
                end(found, window);
        };
        const watch = window => watched.set(window, window.connect('notify::title', look));
        created = global.display.connect('window-created', (_, window) => { watch(window); look(); });
        cancelled = cancellable.connect(() => end(failed, new Gio.IOErrorEnum({code: Gio.IOErrorEnum.CANCELLED, message: 'disabled'})));
        deadline = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, RAISE_S, () => {
            end(failed, new Error(`no browser showed the hub's tab within ${RAISE_S} s`));
            return GLib.SOURCE_REMOVE;
        });
        windows().forEach(watch);
        look();
    });
}

function isHub(tab, origins) {
    const origin = origins.find(o => tab.url.startsWith(`${o}/`));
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
        connection = await new Gio.SocketClient().connect_async(Gio.UnixSocketAddress.new(socket), cancellable);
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
        this._bus = Gio.DBusExportedObject.wrapJSObject(INTERFACE, {
            Press: origins => {
                this._key.press(origins).catch(e => {
                    logUnlessCancelled(e);
                    if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                        Main.notifyError('The hub did not come forward', e.message);
                });
            },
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

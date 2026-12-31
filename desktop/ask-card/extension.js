// The ask card: what is blocked on max, as mx's `notify` keeps it (`notify --help` has the fields), on a card that opens
// by itself under a mark in the top bar. A click on the mark, or on the card outside its buttons, folds it into a pill;
// a click on the pill, or a new ask, opens it.
// `notify` calls Shows on the session bus after each change, and shows a desktop notification where nobody answers.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import Pango from 'gi://Pango';
import Soup from 'gi://Soup?version=3.0';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';

const ASKS = Gio.File.new_for_path(GLib.build_filenamev([GLib.get_user_runtime_dir(), 'notify']));
const HUB_SOCKET = GLib.getenv('CONTAINER_HUB_SOCKET') ||
    GLib.build_filenamev([GLib.get_home_dir(), '.local', 'state', 'container-hub', 'hub.sock']);
const BUS_NAME = 'dev.mwolf.AskCard';
const INTERFACE = `<node><interface name="${BUS_NAME}">
    <method name="Shows"><arg name="key" type="s" direction="in"/><arg name="shown" type="b" direction="out"/></method>
</interface></node>`;
const KEY = Gio.FileIcon.new(Gio.File.new_for_uri(import.meta.url).get_parent().get_child('key.svg'));
const MARGIN = 8;
// The house style's tooltip delay.
const HOVER_MS = 750;

Gio._promisify(Gio.DBusConnection.prototype, 'call');
Gio._promisify(Gio.File.prototype, 'enumerate_children_async');
Gio._promisify(Gio.FileEnumerator.prototype, 'next_files_async');
Gio._promisify(Gio.File.prototype, 'load_contents_async');
Gio._promisify(Gio.Subprocess.prototype, 'communicate_utf8_async');
Gio._promisify(Soup.Session.prototype, 'send_and_read_async');

const AskCard = GObject.registerClass(
class AskCard extends PanelMenu.Button {
    _init() {
        super._init(0.5, 'Asks', true);
        this._asks = new Map();
        // What each session that asks was last found to be called, so that an ask raised again shows it at once.
        this._called = new Map();
        this._folded = false;
        this._cancellable = new Gio.Cancellable();
        this._reads = Promise.resolve();

        this._list = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL});
        this._card = new St.ScrollView({style_class: 'ask-card', child: this._list, reactive: true, track_hover: true,
            hscrollbar_policy: St.PolicyType.NEVER, visible: false});
        Main.layoutManager.addChrome(this._card);
        this._tip = new St.Label({style_class: 'dash-label', visible: false});
        Main.layoutManager.addChrome(this._tip);
        this._tipTimer = 0;
        this._onClick(this._card, () => this._fold(true));
        this._onClick(this, () => this._fold(!this._folded));

        this.connect('notify::allocation', () => this._placeSoon());
        this._card.connect('notify::allocation', () => this._placeSoon());
        Main.layoutManager.connectObject('monitors-changed', () => this._placeSoon(), this);
        Main.sessionMode.connectObject('updated', () => this._draw(), this);
        global.display.connectObject('in-fullscreen-changed', () => this._draw(), this);

        this._object = Gio.DBusExportedObject.wrapJSObject(INTERFACE, this);
        this._object.export(Gio.DBus.session, '/dev/mwolf/AskCard');
        this._name = Gio.bus_own_name_on_connection(Gio.DBus.session, BUS_NAME, Gio.BusNameOwnerFlags.NONE, null, null);
        this._draw();
        this._read().catch(logUnlessCancelled);
    }

    // The answer comes once the card is drawn as the asks are now.
    async ShowsAsync([key], invocation) {
        try {
            await this._read();
            invocation.return_value(new GLib.Variant('(b)', [this._asks.has(key)]));
        } catch (e) {
            invocation.return_dbus_error(`${BUS_NAME}.Failed`, `${e}`);
        }
    }

    // One read at a time, so that an older one never draws over a newer.
    _read() {
        const read = this._reads.then(async () => this._take(await readAsks(this._cancellable)));
        this._reads = read.catch(() => {});
        return read;
    }

    // An ask keeps its place on the card for as long as its key is up.
    _take(found) {
        for (const [key, ask] of this._asks) {
            if (found.has(key))
                continue;
            ask.view.destroy();
            this._asks.delete(key);
        }
        for (const [key, fields] of found) {
            const before = this._asks.get(key);
            if (before?.fields.holder === fields.holder)
                continue;
            const view = this._viewOf(key, fields);
            if (before) {
                this._list.replace_child(before.view, view);
                before.view.destroy();
            } else {
                this._list.add_child(view);
            }
            this._asks.set(key, {fields, view});
            this._folded = false;
        }
        this._draw();
    }

    _fold(folded) {
        this._folded = folded;
        this._draw();
    }

    _draw() {
        const asks = [...this._asks.values()];
        const seen = asks.length > 0 && !Main.sessionMode.isLocked;
        this.visible = seen;
        // A fullscreen window covers the bar, and so the card.
        this._card.visible = seen && !this._folded && !Main.layoutManager.primaryMonitor?.inFullscreen;
        this.get_children().forEach(child => child.destroy());
        if (!seen)
            return;
        asks.forEach(({view}, i) => (i ? view.add_style_class_name('ask-next') : view.remove_style_class_name('ask-next')));
        const more = asks.length > 1 ? `  +${asks.length - 1}` : '';
        const [{fields: first}] = asks;
        this.accessible_name = this._folded ? `${first.summary}${more}` : `${asks.length} waiting for you`;
        if (this._folded) {
            const pill = new St.BoxLayout({style_class: 'ask-pill', y_align: Clutter.ActorAlign.CENTER});
            if (first.touch)
                pill.add_child(keyIcon());
            pill.add_child(new St.Label({text: `${first.summary}${more}`, y_align: Clutter.ActorAlign.CENTER}));
            this.add_child(pill);
        } else {
            this.add_child(new St.Label({style_class: 'ask-mark', text: `${asks.length}`, y_align: Clutter.ActorAlign.CENTER}));
            this._placeSoon();
        }
    }

    // Under the mark, within the screen the bar is on. Later, as an actor cannot be moved while it is laid out.
    _placeSoon() {
        this._placing ||= global.compositor.get_laters().add(Meta.LaterType.BEFORE_REDRAW, () => {
            this._placing = 0;
            const monitor = Main.layoutManager.primaryMonitor;
            if (!monitor || !this._card.visible)
                return GLib.SOURCE_REMOVE;
            const [x, y] = this.get_transformed_position();
            const top = Math.ceil(y + this.height + MARGIN);
            const scale = St.ThemeContext.get_for_stage(global.stage).scale_factor;
            this._card.style = `max-height: ${Math.floor((monitor.y + monitor.height - top - MARGIN) / scale)}px;`;
            this._card.set_position(
                Math.floor(Math.max(monitor.x + MARGIN, Math.min(x + (this.width - this._card.width) / 2,
                    monitor.x + monitor.width - this._card.width - MARGIN))), top);
            return GLib.SOURCE_REMOVE;
        });
    }

    _viewOf(key, fields) {
        const view = new St.BoxLayout({style_class: `ask${fields.text ? ' ask-with-text' : ''}`,
            orientation: Clutter.Orientation.VERTICAL, x_expand: true});
        const title = row(...fields.touch ? [keyIcon()] : [],
            new St.Label({style_class: 'ask-title', text: 'Waiting for you', x_expand: true}),
            new St.Label({style_class: 'ask-quiet', y_align: Clutter.ActorAlign.CENTER,
                text: `${fields.tmux && !fields.tmux.startsWith('%') ? `${fields.tmux}, ` : ''}since ${fields.since}`}));
        view.add_child(title);

        let text = null;
        if (fields.command) {
            view.add_child(wrapped(`lets this run${fields.host ? ` on ${fields.host}` : ''}:`));
            view.add_child(exact(wrapped(fields.command, 'ask-exact')));
        } else if (!fields.text) {
            view.add_child(wrapped(fields.summary));
        }
        if (fields.text) {
            text = new St.Label({style_class: 'ask-exact', text: fields.text});
            text.clutter_text.set({line_wrap: false, ellipsize: Pango.EllipsizeMode.NONE});
            view.add_child(exact(text));
        }
        if (fields.body && !fields.text)
            view.add_child(wrapped(fields.body));

        const acts = [];
        if (fields.yes) {
            // The sum is of what the label holds, so that a yes is to what was seen.
            acts.push(this._button('Yes', 'Have the YubiKey sign this text', 'ask-button-main', () => run([`${fields.bin}/notify`, 'yes', key,
                GLib.compute_checksum_for_string(GLib.ChecksumType.SHA256, text.text, -1)])));
        }
        const job = verb => run([`${fields.bin}/job`, verb, fields.job], fields.jobs ? {JOB_STATE_DIR: fields.jobs} : {});
        if (fields.start)
            acts.push(this._button('Start', `Start ${fields.job}, which waits for this`, 'ask-button-main', () => job('start')));
        if (fields.tmux) {
            acts.push(this._button(...fields.job ? ['Go to job', `Go to the terminal of ${fields.job}`] : ['Go to terminal', 'Go to the terminal that asks'],
                fields.start ? '' : 'ask-button-main', () => run([`${fields.bin}/notify`, 'go', key]), true));
        }
        if (fields.job)
            acts.push(this._button('Stop job', `Stop ${fields.job}, and what it runs`, '', () => job('stop')));
        if (acts.length)
            view.add_child(row(...acts));
        // What is said of a text changes as the asking goes on, below the button so as not to move it.
        if (fields.body && fields.text)
            view.add_child(wrapped(fields.body));
        if (fields.session)
            view.add_child(this._asker(fields));
        return view;
    }

    // The agent's session that asks.
    _asker({session, bin}) {
        const who = wrapped('', 'ask-quiet');
        let gone = false;
        who.connect('destroy', () => (gone = true));
        const draw = () => {
            who.text = `asked by ${this._called.get(session) ?? `session ${session}`}`;
        };
        draw();
        const record = async () => JSON.parse(await run([`${bin}/sessions`, 'records', session])).sessions[0];
        record().then(found => {
            if (found?.names.length)
                this._called.set(session, `“${found.names[0]}” (${found.code})`);
            if (!gone)
                draw();
        }).catch(logUnlessCancelled);
        // The hub knows a session by the id its base harness gave its latest context, which a /clear changes.
        const unit = async () => (await record())?.contexts.at(-1)?.id ?? session;
        const small = (label, hint, act) => this._button(label, hint, 'ask-button-small', act, true);
        const box = new St.BoxLayout({style_class: 'ask-row', orientation: Clutter.Orientation.VERTICAL});
        box.add_child(who);
        box.add_child(row(
            small('its terminal', 'Go to the terminal of the session that asks', async () => {
                const {token} = await askHub('GET', '/api/token', this._cancellable);
                await askHub('POST', '/api/jump', this._cancellable, {unit: await unit()}, token);
            }),
            small('in the hub', 'Go to its page in the hub, in the browser', async () => {
                const {origins} = await askHub('GET', '/.health', this._cancellable);
                await Gio.DBus.session.call('dev.mwolf.HubKey', '/dev/mwolf/HubKey', 'dev.mwolf.HubKey', 'Open',
                    new GLib.Variant('(ass)', [origins, `/u/${encodeURIComponent(await unit())}`]), null,
                    Gio.DBusCallFlags.NONE, -1, this._cancellable);
            }),
            small('copy link', 'Copy the address of its page in the hub', async () => {
                const {url} = await askHub('GET', '/.health', this._cancellable);
                copy(`${url}/u/${encodeURIComponent(await unit())}`);
            }),
            small('copy id', `Copy ${session}`, async () => copy(session))));
        return box;
    }

    // While its act runs a button takes no second click, nor after it unless `again`: the ask is then to go.
    _button(label, hint, style, act, again = false) {
        const button = new St.Button({label, style_class: `ask-button ${style}`});
        let gone = false;
        button.connect('destroy', () => {
            gone = true;
            this._hint(null);
        });
        button.connect('notify::hover', () => this._hint(!gone && button.hover && button, hint));
        button.connect('notify::mapped', () => this._hint(null));
        button.connect('clicked', async () => {
            button.reactive = false;
            let failed = false;
            try {
                await act();
            } catch (e) {
                failed = true;
                if (!this._cancellable.is_cancelled())
                    Main.notify('Asks', `${label}: ${e.message}`);
            }
            if (!gone && (again || failed))
                button.reactive = true;
        });
        return button;
    }

    // Shows what a button does, under it; none for no button.
    _hint(button, text = '') {
        if (this._tipTimer)
            GLib.source_remove(this._tipTimer);
        this._tipTimer = 0;
        this._tip.hide();
        if (!button)
            return;
        this._tipTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, HOVER_MS, () => {
            this._tipTimer = 0;
            this._tip.text = text;
            this._tip.show();
            const [x, y] = button.get_transformed_position();
            const [width, height] = button.get_transformed_size();
            this._tip.set_position(
                Math.floor(Math.clamp(x + (width - this._tip.width) / 2, 0, global.stage.width - this._tip.width)),
                Math.floor(y + height + 4));
            return GLib.SOURCE_REMOVE;
        });
    }

    _onClick(actor, act) {
        const click = new Clutter.ClickGesture();
        click.connect('recognize', act);
        actor.add_action(click);
    }

    _onDestroy() {
        this._cancellable.cancel();
        Gio.bus_unown_name(this._name);
        this._object.unexport();
        if (this._placing)
            global.compositor.get_laters().remove(this._placing);
        Main.layoutManager.disconnectObject(this);
        Main.sessionMode.disconnectObject(this);
        global.display.disconnectObject(this);
        this._card.destroy();
        this._hint(null);
        this._tip.destroy();
        super._onDestroy();
    }
});

// Every ask that is up, by its key, the oldest first.
async function readAsks(cancellable) {
    const asks = [];
    try {
        const listed = await ASKS.enumerate_children_async('standard::name,time::modified',
            Gio.FileQueryInfoFlags.NONE, GLib.PRIORITY_DEFAULT, cancellable);
        for (;;) {
            const infos = await listed.next_files_async(100, GLib.PRIORITY_DEFAULT, cancellable);
            if (!infos.length)
                break;
            // A name with a dot in front is a file `notify` is still at.
            asks.push(...infos.filter(info => !info.get_name().startsWith('.')));
        }
    } catch (e) {
        if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
            throw e;
    }
    asks.sort((a, b) => a.get_modification_date_time().compare(b.get_modification_date_time()));
    const read = new Map();
    for (const info of asks) {
        try {
            const [bytes] = await ASKS.get_child(info.get_name()).load_contents_async(cancellable);
            const fields = new TextDecoder().decode(bytes).split('\0').slice(0, -1).map(field => {
                const at = field.indexOf('=');
                return [field.slice(0, at), field.slice(at + 1)];
            });
            read.set(info.get_name(), {...Object.fromEntries(fields),
                since: info.get_modification_date_time().to_local().format('%H:%M')});
        } catch (e) {
            // Withdrawn since it was listed.
            if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
                throw e;
        }
    }
    return read;
}

// What the command prints; where it fails, an error with the last line it said. It outlives the card.
async function run(argv, env = {}) {
    const launcher = new Gio.SubprocessLauncher({flags: Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE});
    Object.entries(env).forEach(([name, value]) => launcher.setenv(name, value, true));
    const command = launcher.spawnv(argv);
    const [out, err] = await command.communicate_utf8_async(null, null);
    if (!command.get_successful())
        throw new Error(err.trim().split('\n').pop() || `${argv.join(' ')} failed`);
    return out;
}

// The container hub's answer, over the socket that only max's own programs reach (`container-hub --help`).
async function askHub(method, path, cancellable, body = null, token = null) {
    const session = new Soup.Session({remote_connectable: Gio.UnixSocketAddress.new(HUB_SOCKET), timeout: 15});
    const message = Soup.Message.new(method, `http://localhost${path}`);
    if (token)
        message.request_headers.append('X-Hub-Token', token);
    if (body)
        message.set_request_body_from_bytes('application/json', new GLib.Bytes(JSON.stringify(body)));
    let said;
    try {
        said = await session.send_and_read_async(message, GLib.PRIORITY_DEFAULT, cancellable);
    } catch (e) {
        throw new Error(`the hub does not answer: ${e.message}`);
    }
    const answer = JSON.parse(new TextDecoder().decode(said.get_data()));
    if (message.status_code !== 200)
        throw new Error(answer.error);
    return answer;
}

function copy(text) {
    St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, text);
}

function row(...children) {
    const box = new St.BoxLayout({style_class: 'ask-row'});
    children.forEach(child => box.add_child(child));
    return box;
}

function wrapped(text, style = '') {
    const label = new St.Label({text, style_class: style});
    label.clutter_text.set({line_wrap: true, line_wrap_mode: Pango.WrapMode.WORD_CHAR, ellipsize: Pango.EllipsizeMode.NONE});
    return label;
}

// A box in which the whole of a label can be scrolled to.
function exact(label) {
    const box = new St.BoxLayout();
    box.add_child(label);
    return new St.ScrollView({style_class: 'ask-exact-box', child: box, overlay_scrollbars: false});
}

function keyIcon() {
    return new St.Icon({gicon: KEY, icon_size: 16, y_align: Clutter.ActorAlign.CENTER,
        accessible_name: 'takes a touch'});
}

function logUnlessCancelled(e) {
    if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
        logError(e, 'ask-card');
}

export default class AskCardExtension extends Extension {
    enable() {
        this._card = new AskCard();
        Main.panel.addToStatusArea(this.uuid, this._card, 0, 'right');
    }

    // Enabled on the lock screen too, where it draws nothing: disabled there, it would leave an ask that comes meanwhile
    // to a notification, and show it a second time once max is back.
    disable() {
        this._card.destroy();
        this._card = null;
    }
}

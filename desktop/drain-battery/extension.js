// A battery in the top bar for each subscription's week, and a panel under it that says how far down the drain may take
// each: by its point, by the words of its sentence, or in max's own words. It shows what `drain watch` says and changes
// nothing but by `drain`, which finds the host the drain runs on by itself (`drain --help`).
//
// What a week comes to, in words and as a drawing, is the agents repo's mx/hub/page/week.js, which the hub's page of the
// drain runs too; this file paints it with Cairo and lays it out with St.
import Atk from 'gi://Atk';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Pango from 'gi://Pango';
import PangoCairo from 'gi://PangoCairo';
import Soup from 'gi://Soup?version=3.0';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

const HOME = GLib.get_home_dir();
const AGENTS = `${HOME}/repos/github/MaxWolf-01/agents`;
const HUB_SOCKET = GLib.getenv('CONTAINER_HUB_SOCKET') || `${HOME}/.local/state/container-hub/hub.sock`;
// No event says the drain's host is back after the stream broke, beyond a change of network.
const RETRY_SECONDS = 60;
// The house style's tooltip delays.
const HOVER_MS = 750, FOCUS_MS = 500;
const SIGTERM = 15; // uv hands it on to the drain, which a kill would leave running
const PACE_ICONS = {pause: 'media-playback-pause-symbolic', play: 'media-playback-start-symbolic', fast: 'media-seek-forward-symbolic'};

const Week = await import(`file://${AGENTS}/mx/hub/page/week.js`);
const {changes} = await import(`file://${AGENTS}/mx/hub/page/changes.js`);

Gio._promisify(Gio.DBusConnection.prototype, 'call');
Gio._promisify(Gio.Subprocess.prototype, 'communicate_utf8_async');
Gio._promisify(Soup.Session.prototype, 'send_and_read_async');

const now = () => GLib.get_real_time() / 1e6;
const filled = (box, ...children) => {
    children.forEach(child => box.add_child(child));
    return box;
};
const row = (style_class, ...children) => filled(new St.BoxLayout({style_class}), ...children);
const column = (style_class, ...children) => filled(new St.BoxLayout({style_class, orientation: Clutter.Orientation.VERTICAL}), ...children);
const label = (style_class, text = '') => new St.Label({style_class, text, y_align: Clutter.ActorAlign.CENTER});

// ---- what week.js draws

const LINE = {width: 412, height: 92, box: {x0: 1, x1: 400, y0: 5, y1: 73}}; // the point, at the week's end, reaches past it
const BATTERY = {width: 34, height: 19};
// The roles that are a wash of another colour.
const WASHES = {today: ['muted', 0.17], spent: ['muted', 0.1]};

// A drawing of week.js's, in the colours the stylesheet names `-drain-<role>` and, for `ink`, the text's.
const Drawing = GObject.registerClass(
class Drawing extends St.DrawingArea {
    _init(size, props) {
        super._init(props);
        this._size = size;
        this._shapes = [];
    }

    draw(shapes) {
        this._shapes = shapes;
        this.queue_repaint();
    }

    vfunc_repaint() {
        const cr = this.get_context(), node = this.get_theme_node();
        const source = (role, opacity = 1) => {
            const [name, wash] = WASHES[role] ?? [role, 1], [named, colour] = node.lookup_color(`-drain-${name}`, true);
            const {red, green, blue} = named ? colour : node.get_foreground_color();
            cr.setSourceRGBA(red / 255, green / 255, blue / 255, wash * opacity);
        };
        const scale = this.get_surface_size()[0] / this._size.width;
        cr.scale(scale, scale);
        this._shapes.forEach(shape => paint(cr, shape, source, node.get_font()));
        cr.$dispose();
    }
});

function paint(cr, shape, source, font) {
    if (shape.text) {
        const layout = PangoCairo.create_layout(cr), [x, y] = shape.at, sized = font.copy();
        sized.set_absolute_size(shape.size * Pango.SCALE);
        layout.set_font_description(sized);
        layout.set_text(shape.text, -1);
        const wide = layout.get_pixel_size()[0];
        cr.moveTo(x - {start: 0, middle: wide / 2, end: wide}[shape.anchor ?? 'start'], y - layout.get_baseline() / Pango.SCALE);
        source(shape.fill);
        PangoCairo.show_layout(cr, layout);
        cr.newPath();
        return;
    }
    trace(cr, shape);
    if (shape.fill === 'hatch') {
        hatch(cr, source);
    } else if (shape.fill) {
        source(shape.fill, shape.opacity);
        cr.fillPreserve();
    }
    if (shape.stroke) {
        source(shape.stroke, shape.opacity);
        cr.setLineWidth(shape.width ?? 1);
        cr.setDash(shape.dash ?? [], 0);
        cr.stroke();
    }
    cr.newPath();
}

function trace(cr, {path, closed, rect, round, circle}) {
    if (path) {
        path.forEach(([x, y]) => cr.lineTo(x, y));
        if (closed)
            cr.closePath();
    } else if (circle) {
        cr.arc(...circle, 0, 2 * Math.PI);
    } else {
        const [x, y, w, h] = rect, r = Math.min(round ?? 0, w / 2, h / 2);
        [[x + w - r, y + r, -0.5], [x + w - r, y + h - r, 0], [x + r, y + h - r, 0.5], [x + r, y + r, 1]]
            .forEach(([cx, cy, from]) => cr.arc(cx, cy, r, from * Math.PI, (from + 0.5) * Math.PI));
        cr.closePath();
    }
}

function hatch(cr, source) {
    cr.save();
    cr.clip();
    source('red', 0.13);
    cr.paint();
    source('red', 0.6);
    cr.setLineWidth(1.6);
    for (let x = -LINE.height; x < LINE.width; x += 8) {
        cr.moveTo(x, LINE.height);
        cr.lineTo(x + LINE.height, 0);
    }
    cr.stroke();
    cr.restore();
}

// ---- a week in the bar

const Small = GObject.registerClass(
class Small extends St.BoxLayout {
    _init(hint) {
        super._init({style_class: 'drain-small', reactive: true, track_hover: true, y_align: Clutter.ActorAlign.CENTER});
        this._battery = new Drawing(BATTERY, {style_class: 'drain-small-battery', y_align: Clutter.ActorAlign.CENTER});
        this._name = label('');
        this._word = label('drain-small-word');
        this._word.clutter_text.ellipsize = Pango.EllipsizeMode.NONE; // in a full bar the names give way
        filled(this, this._name, this._battery, this._word);
        hint(this, () => this._closer);
    }

    update(b) {
        const word = Week.word(b, now());
        this._closer = Week.closer(b, now());
        this._name.text = b.name;
        this._battery.draw(Week.battery(b, now()));
        this._word.text = word?.text ?? '';
        this._word.visible = word !== null;
        this._word.style_class = `drain-small-word${word?.red ? ' drain-small-red' : ''}`;
    }
});

// ---- a week in the panel

// The week's line with the point on it. `tries` is told where the point is dragged to, `lets` whether it stays there, and
// `nudges` where a key moves it.
const Line = GObject.registerClass(
class Line extends Drawing {
    _init({tries, lets, nudges}) {
        super._init(LINE, {style_class: 'drain-line', reactive: true, track_hover: true, accessible_role: Atk.Role.SLIDER});
        this._nudges = nudges;
        this._lets = lets;
        this._grab = null;
        const pan = new Clutter.PanGesture();
        pan.set_begin_threshold(0);
        const at = () => {
            const {x, y} = pan.get_centroid(), scale = this.width / LINE.width;
            return [x / scale, y / scale];
        };
        pan.connect('recognize', () => {
            const [x, y] = at();
            if (!this._grip || Math.hypot(x - this._grip.x, y - this._grip.y) > 16)
                return;
            this._grab = global.stage.grab(this);
            this.grab_key_focus();
            this._show();
        });
        pan.connect('pan-update', () => this._grab && tries(Week.dragged(this._b, ...at(), LINE.box, now())));
        pan.connect('end', () => this._drop(true));
        pan.connect('cancel', () => this._drop(false));
        this.add_action(pan);
        ['notify::hover', 'key-focus-in', 'key-focus-out'].forEach(signal => this.connect(signal, () => this._show()));
        this.connect('destroy', () => this._grab?.dismiss());
    }

    _drop(keeps) {
        if (!this._grab)
            return;
        this._grab.dismiss();
        this._grab = null;
        this._lets(keeps);
        this._show();
    }

    vfunc_key_press_event(event) {
        const key = {[Clutter.KEY_Up]: 'ArrowUp', [Clutter.KEY_Down]: 'ArrowDown', [Clutter.KEY_Left]: 'ArrowLeft', [Clutter.KEY_Right]: 'ArrowRight',
            [Clutter.KEY_Page_Up]: 'PageUp', [Clutter.KEY_Page_Down]: 'PageDown'}[event.get_key_symbol()];
        const to = key && this._grip && Week.nudged(this._b, key, !!(event.get_state() & Clutter.ModifierType.SHIFT_MASK), now());
        if (!to)
            return super.vfunc_key_press_event(event);
        this._nudges(to);
        return Clutter.EVENT_STOP;
    }

    update(b) {
        this._b = b;
        this._grip = Week.grip(b, LINE.box, now());
        this.can_focus = this._grip !== null;
        this.accessible_name = `How far down the drain may take ${b.name}, and by when${this._grip ? `: ${this._grip.text}` : ''}`;
        this._show();
    }

    _show() {
        if (!this._b)
            return;
        const held = this._grab !== null || this.has_key_focus(), {x, y, text} = this._grip ?? {};
        // Beside the point, or, where that leaves the drawing, clear of the line that comes down to it.
        const wide = 7 * text?.length + 4, beside = x + 14 + wide < LINE.width;
        const left = beside ? x + 14 : LINE.width - wide, top = beside ? Math.max(y - 20, 0) : y < 42 ? y + 12 : y - 42;
        this.draw([...Week.line(this._b, now(), LINE.width, LINE.box), ...this._grip ? [
            {circle: [x, y, 10], fill: 'ground', stroke: held ? 'accent' : 'edge', width: held ? 2 : 1},
            {circle: [x, y, 6.5], fill: 'accent'},
            ...held || this.hover ? [{rect: [left, top, wide, 16], round: 3, fill: 'ground', opacity: 0.85}, {text, at: [left + wide / 2, top + 12], anchor: 'middle', size: 12, fill: 'strong'}] : [],
        ] : []]);
    }
});

// Its children side by side, in as many lines as its width takes.
const Flow = GObject.registerClass(
class Flow extends St.Widget {
    _place(width, put = () => {}) {
        let x = 0, y = 0, high = 0;
        for (const child of this.get_children()) {
            const [, w] = child.get_preferred_width(-1), [, h] = child.get_preferred_height(w);
            if (x > 0 && x + w > width)
                [x, y, high] = [0, y + high, 0];
            put(child, new Clutter.ActorBox({x1: x, y1: y, x2: x + w, y2: y + h}));
            x += w + 4;
            high = Math.max(high, h);
        }
        return y + high;
    }

    vfunc_get_preferred_width() {
        return [0, 0];
    }

    vfunc_get_preferred_height(width) {
        const height = this._place(width);
        return [height, height];
    }

    vfunc_allocate(box) {
        this.set_allocation(box);
        this._place(box.get_width(), (child, at) => child.allocate(at));
    }
});

// One subscription's week: how it stands, the line, and what the drain may do with it in words.
const Section = GObject.registerClass(
class Section extends St.BoxLayout {
    _init({change, offer, hint, line}) {
        super._init({style_class: 'drain-week', orientation: Clutter.Orientation.VERTICAL});
        this._offer = offer;
        this._said = '';
        this._name = label('drain-name');
        this._left = label('drain-dim');
        this._left.x_expand = true;
        this._paces = Object.fromEntries(Object.entries(PACE_ICONS).map(([pace, icon_name]) => {
            const button = new St.Button({style_class: `drain-pace drain-pace-${pace}`, can_focus: true, accessible_name: Week.PACES[pace], accessible_role: Atk.Role.RADIO_BUTTON,
                child: new St.Icon({icon_name, icon_size: 14})});
            button.connect('clicked', () => change(Week.press(this._b, pace, now())));
            hint(button, () => Week.PACES[pace]);
            return [pace, button];
        }));
        this._line = new Line(line);
        this._says = column('drain-says');
        filled(this, row('drain-week-head', this._name, this._left, row('drain-paces', ...Object.values(this._paces))), this._line, this._says);
    }

    update(b) {
        this._b = b;
        const {end} = Week.weekOf(b, now()), pace = Week.paceOf(b, now());
        this._name.text = b.name;
        this._left.text = Week.isUnread(b, now()) ? '' : `${Week.percent(Week.forecast(b, now()).left)} left until ${Week.when(end, now())}`;
        Object.entries(this._paces).forEach(([name, button]) => {
            button.checked = name === pace;
        });
        this._line.update(b);
        this._say(Week.says(b, now()));
    }

    _say(lines) {
        if (this._said === JSON.stringify(lines))
            return;
        this._said = JSON.stringify(lines);
        const held = Object.keys(this._words ?? {}).find(menu => this._words[menu].has_key_focus());
        this._words = {};
        this._says.destroy_all_children();
        for (const line of lines)
            this._says.add_child(filled(new Flow(), ...this._tokens(line)));
        this._words[held]?.grab_key_focus();
    }

    // The sentence in pieces a line can break between. What follows a word of a menu with no space, a comma, stays at it.
    _tokens(line) {
        const tokens = [];
        line.forEach(({text, menu, red}) => {
            if (menu) {
                const button = this._words[menu] = new St.Button({style_class: 'drain-word', label: text, can_focus: true, accessible_role: Atk.Role.PUSH_BUTTON_MENU});
                button.connect('clicked', () => this._offer(menu, button));
                tokens.push(row('', button));
                return;
            }
            const [glued, ...words] = text.split(' ');
            if (glued && tokens.length)
                tokens.at(-1).add_child(label('', glued));
            else if (glued)
                words.unshift(glued);
            words.filter(Boolean).forEach(word => tokens.push(row('', label(red ? 'drain-red' : '', word))));
        });
        return tokens;
    }
});

// ---- the panel

const DrainBattery = GObject.registerClass(
class DrainBattery extends PanelMenu.Button {
    _init() {
        super._init(0.5, 'Drain battery');
        this._cancellable = new Gio.Cancellable();
        this._state = null;
        this._failed = 'Waiting for the drain.';
        this._refused = null;
        this._shown = {}; // by budget, its battery in the bar and its section in the panel
        this._changes = changes({
            send: args => this._run(args).then(() => null, e => this._cancellable.is_cancelled() ? new Promise(() => {}) : e.message),
            changed: () => this._show(),
            answered: why => {
                this._refused = why;
                if (why !== null)
                    this._follow(); // it says what stood
                this._show();
            },
        });
        this._buildHint();
        this._bar = row('drain-bar', label('', 'drain'));
        this.add_child(this._bar);
        this._buildPanel();

        this._settings = St.Settings.get();
        this._settings.connectObject('notify::color-scheme', () => this._dress(), this);
        this._dress();
        Gio.NetworkMonitor.get_default().connectObject('network-changed', () => this._watch || this._follow(), this);
        // The week goes on with no word of the drain's.
        this._minutes = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 60, () => {
            this._show();
            return GLib.SOURCE_CONTINUE;
        });
        this._show();
        this._follow();
    }

    _buildPanel() {
        this._trouble = label('drain-trouble drain-red');
        this._trouble.clutter_text.set({line_wrap: true, ellipsize: Pango.EllipsizeMode.NONE});
        this._weeks = new St.Widget({style_class: 'drain-weeks', layout_manager: new Clutter.GridLayout({column_spacing: 36, row_spacing: 18})});
        this._prompt = new St.Entry({style_class: 'drain-prompt', can_focus: true, x_expand: true, hint_text: 'what the drain should do, in your words',
            accessible_name: 'What the drain should do, in your words'});
        this._prompt.clutter_text.set({single_line_mode: false, activatable: false, line_wrap: true, line_wrap_mode: Pango.WrapMode.WORD_CHAR, ellipsize: Pango.EllipsizeMode.NONE});
        this._prompt.clutter_text.connect('key-press-event', (_, event) => this._typed(event));
        this._prompt.clutter_text.connect('text-changed', () => this._showPrompt());
        this._send = this._button('drain-send', 'document-send-symbolic', '', 'Tell the drain (enter)', () => this._tell());
        const page = this._button('drain-open', 'web-browser-symbolic', 'what the week went into', 'Opens the hub at what runs now, what comes next and what was done', () => this._openPage());
        this._foot = row('drain-foot', row('drain-prompt-box', this._prompt, this._send), page);
        this._panel = column('drain-panel', this._trouble, this._weeks, this._foot);
        const scroll = new St.ScrollView({hscrollbar_policy: St.PolicyType.NEVER, overlay_scrollbars: true, child: this._panel});
        this.menu.box.add_style_class_name('drain-menu');
        this.menu.box.add_child(scroll);
        this.menu.connect('open-state-changed', (_, open) => open ? this._show() : this._choices.close());

        this._choices = new PopupMenu.PopupMenu(null, 0, St.Side.TOP);
        this._choices.box.add_style_class_name('drain-menu');
        Main.uiGroup.add_child(this._choices.actor);
        this._choices.actor.hide();
        new PopupMenu.PopupMenuManager(this).addMenu(this._choices);
        this._choices.connect('open-state-changed', (_, open) => open || this._show());
    }

    _button(style_class, icon_name, text, says, act) {
        const button = new St.Button({style_class, can_focus: true, y_align: Clutter.ActorAlign.START, accessible_name: text || says,
            child: row('drain-button-row', ...text ? [label('', text)] : [], new St.Icon({icon_name, icon_size: 15}))});
        button.connect('clicked', act);
        if (says)
            this._hintAt(button, () => says);
        return button;
    }

    // The house's colours, by GNOME's own day and night.
    _dress() {
        const night = this._settings.color_scheme === St.SystemColorScheme.PREFER_DARK;
        for (const {box} of [this.menu, this._choices]) {
            box.remove_style_class_name(night ? 'drain-day' : 'drain-night');
            box.add_style_class_name(night ? 'drain-night' : 'drain-day');
        }
    }

    _show() {
        const trouble = this._refused ? `The drain did not take it: ${this._refused}` : this._failed || (this._state.running ? '' : 'The drain does not run, so nothing starts until it does.');
        this._trouble.text = trouble;
        this._trouble.visible = trouble !== '';
        this._weeks.visible = this._foot.visible = this._state !== null;
        this._bar.opacity = this._failed ? 130 : 255;
        // A word whose choices are open stays as it is, since they hang on it.
        if (!this._state || this._choices.isOpen)
            return;
        Object.entries(this._state.budgets).forEach(([id, said], i) => {
            const b = this._changes.shown(id, said), shown = this._shown[id] ??= this._add(id, i);
            shown.small.update(b);
            shown.section.update(b);
        });
    }

    _add(id, i) {
        if (i === 0)
            this._bar.destroy_all_children();
        const hint = (actor, says) => this._hintAt(actor, says), said = () => this._state.budgets[id];
        const change = what => this._changes.change(id, said(), what);
        const small = new Small(hint), section = new Section({change, hint,
            offer: (word, source) => this._offer(id, word, source, change),
            line: {tries: to => this._changes.attempt(id, to), lets: keeps => this._changes.drop(said(), keeps), nudges: to => this._changes.nudge(id, said(), to)}});
        this._bar.add_child(small);
        this._weeks.layout_manager.attach(section, i % 2, Math.floor(i / 2), 1, 1);
        return {small, section};
    }

    _offer(id, word, source, change) {
        this._choices.removeAll();
        this._choices.sourceActor = source;
        const choices = Week.choices(this._changes.shown(id, this._state.budgets[id]), word, now()).map(({label: text, small, on, change: to}) => {
            const item = new PopupMenu.PopupMenuItem(text);
            item.setOrnament(on ? PopupMenu.Ornament.DOT : PopupMenu.Ornament.NONE);
            item.label.x_expand = true;
            item.add_child(label('drain-dim', small));
            item.connect('activate', () => change(to));
            this._choices.addMenuItem(item);
            return {item, on};
        });
        this._choices.open();
        (choices.find(({on}) => on) ?? choices[0]).item.grab_key_focus();
    }

    // ---- his own words

    _typed(event) {
        if (![Clutter.KEY_Return, Clutter.KEY_KP_Enter].includes(event.get_key_symbol()) || event.get_state() & Clutter.ModifierType.SHIFT_MASK)
            return Clutter.EVENT_PROPAGATE;
        this._tell();
        return Clutter.EVENT_STOP;
    }

    _tell() {
        this.menu.actor.grab_key_focus();
        this._prompt.text = this._prompt.text.trim();
        this._changes.tell(this._prompt.text);
        this._showPrompt();
    }

    _showPrompt() {
        if (!this._state)
            return;
        const {clutter_text: typed} = this._prompt, was = typed.text, at = typed.cursor_position < 0 ? was.length : typed.cursor_position;
        const {text, changed} = this._changes.field(this._state.prompt, was);
        this._send.opacity = changed ? 255 : 0;
        this._send.reactive = this._send.can_focus = changed;
        if (text !== was) {
            typed.text = text;
            typed.set_cursor_position(Week.caret(was, text, at));
        }
    }

    // ---- the drain

    _hear(state) {
        this._state = state;
        this._failed = '';
        this._showPrompt();
        this._show();
    }

    // One `watch` at a time: a new one replaces the stream that broke.
    _follow() {
        if (this._retry)
            GLib.source_remove(this._retry);
        this._retry = 0;
        this._watch?.send_signal(SIGTERM);
        let watch;
        try {
            watch = this._watch = this._spawn(['watch'], Gio.SubprocessFlags.STDERR_MERGE);
        } catch (e) {
            this._lost(e.message);
            return;
        }
        const lines = new Gio.DataInputStream({base_stream: watch.get_stdout_pipe()});
        let why = '';
        const next = () => lines.read_line_async(GLib.PRIORITY_DEFAULT, this._cancellable, (_, result) => {
            let line;
            try {
                [line] = lines.read_line_finish_utf8(result);
            } catch (e) {
                if (e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                    return;
                line = null;
            }
            if (this._watch !== watch)
                return;
            if (line === null) {
                this._lost(why);
                return;
            }
            try {
                const state = JSON.parse(line);
                this._changes.heard();
                this._hear(state);
            } catch (e) {
                if (!(e instanceof SyntaxError))
                    throw e;
                why = line.trim() || why; // what it says in words is why it ends
            }
            next();
        });
        next();
    }

    _lost(why) {
        this._watch = null;
        this._failed = why ? `The drain cannot be reached: ${why}` : 'The drain stopped answering. It is asked again every minute.';
        this._show();
        this._retry = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, RETRY_SECONDS, () => {
            this._retry = 0;
            this._follow();
            return GLib.SOURCE_REMOVE;
        });
    }

    _spawn(args, flags) {
        const launcher = new Gio.SubprocessLauncher({flags: Gio.SubprocessFlags.STDOUT_PIPE | flags});
        // GNOME's own PATH has no Nix profile on it, where the uv that runs `drain` is.
        launcher.setenv('PATH', `${HOME}/.nix-profile/bin:${GLib.getenv('PATH')}`, true);
        return launcher.spawnv([`${AGENTS}/bin/drain`, ...args]);
    }

    // Runs a command to its end; where it fails, an error with the last line it said.
    async _run(args) {
        const command = this._spawn(args, Gio.SubprocessFlags.STDERR_MERGE);
        const [said] = await command.communicate_utf8_async(null, this._cancellable);
        if (!command.get_successful())
            throw new Error(said.trim().split('\n').pop() || `drain ${args[0]} failed`);
    }

    // The drain's page over the hub's tab, which the hub key brings forward (desktop/hub-key).
    async _openPage() {
        this.menu.close();
        try {
            const session = new Soup.Session({remote_connectable: Gio.UnixSocketAddress.new(HUB_SOCKET), timeout: 15});
            const said = await session.send_and_read_async(Soup.Message.new('GET', 'http://localhost/.health'), GLib.PRIORITY_DEFAULT, this._cancellable);
            const {origins} = JSON.parse(new TextDecoder().decode(said.get_data()));
            await Gio.DBus.session.call('dev.mwolf.HubKey', '/dev/mwolf/HubKey', 'dev.mwolf.HubKey', 'Open',
                new GLib.Variant('(ass)', [origins, '#drain']), null, Gio.DBusCallFlags.NONE, -1, this._cancellable);
        } catch (e) {
            if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                Main.notify('Drain', `Its page cannot be opened: ${e.message}`);
        }
    }

    // ---- what a control says at a closer look

    _buildHint() {
        this._hint = new St.Label({style_class: 'dash-label drain-hint', visible: false});
        this._hint.clutter_text.set({line_wrap: true, ellipsize: Pango.EllipsizeMode.NONE});
        Main.layoutManager.addTopChrome(this._hint);
        this._hinting = 0;
    }

    _hintAt(actor, says) {
        const hide = () => {
            if (this._hinting)
                GLib.source_remove(this._hinting);
            this._hinting = 0;
            this._hint.hide();
        };
        const show = after => {
            hide();
            this._hinting = GLib.timeout_add(GLib.PRIORITY_DEFAULT, after, () => {
                this._hinting = 0;
                this._hint.text = says() ?? '';
                this._hint.visible = actor.mapped && this._hint.text !== '' && !(this.contains(actor) && this.menu.isOpen);
                const [x, y] = actor.get_transformed_position(), [width, height] = actor.get_transformed_size();
                this._hint.set_position(Math.round(Math.clamp(x + (width - this._hint.width) / 2, 4, global.stage.width - this._hint.width - 4)), Math.round(y + height + 6));
                Main.uiGroup.set_child_above_sibling(this._hint, null);
                return GLib.SOURCE_REMOVE;
            });
        };
        actor.connect('notify::hover', () => actor.hover ? show(HOVER_MS) : hide());
        actor.connect('key-focus-in', () => show(FOCUS_MS));
        actor.connect('key-focus-out', hide);
        actor.connect('button-press-event', () => {
            hide();
            return Clutter.EVENT_PROPAGATE;
        });
    }

    _onDestroy() {
        this._cancellable.cancel();
        this._watch?.send_signal(SIGTERM);
        [this._retry, this._minutes, this._hinting].filter(Boolean).forEach(source => GLib.source_remove(source));
        this._settings.disconnectObject(this);
        Gio.NetworkMonitor.get_default().disconnectObject(this);
        this._choices.destroy();
        this._hint.destroy();
        super._onDestroy();
    }
});

export default class DrainBatteryExtension extends Extension {
    enable() {
        this._battery = new DrainBattery();
        Main.panel.addToStatusArea(this.uuid, this._battery, 0, 'right');
    }

    disable() {
        this._battery.destroy();
        this._battery = null;
    }
}

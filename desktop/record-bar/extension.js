// The record bar: record, pause and stop `rec` from the top bar, and a panel
// that takes the latest recordings on through `scribe`. What the recorder
// does is streamed over its socket (`rec --help`).
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Pango from 'gi://Pango';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';

const HOME = GLib.get_home_dir();
const RUNTIME = GLib.get_user_runtime_dir();
const PROJECTS = `${HOME}/Documents/scribe`;
const ME = 'Max';
const LATEST = 8;
// The session's PATH has neither ~/bin nor mx's commands. The order is that of
// zsh/exports: notify-send has to be the profile's (nix/home/desktop.nix), and
// so has the claude that picks the login (nix/home/claude-token.sh).
const PATH = [
    `${HOME}/.nix-profile/bin`,
    '/usr/local/bin',
    `${HOME}/.dotfiles/secrets/bin`,
    `${HOME}/.local/bin`,
    `${HOME}/bin`,
    GLib.getenv('PATH'),
    `${HOME}/repos/github/MaxWolf-01/agents/mx/bin`,
].join(':');
// The house style's tooltip delays.
const HOVER_MS = 750;
const FOCUS_MS = 500;
const COSTS = 'Makes the transcript, notes and a report.\nThe transcription is paid by the hour, and once.';

const RecordBar = GObject.registerClass(
class RecordBar extends PanelMenu.Button {
    _init() {
        super._init(0.5, 'Recording');
        // The buttons inside answer the pointer; the panel button around them
        // would light up as one piece.
        this.reactive = false;
        this.track_hover = false;
        this.can_focus = false;

        const strip = new St.BoxLayout({style_class: 'record-bar', y_align: Clutter.ActorAlign.CENTER});
        this.add_child(strip);
        this._record = new St.Button({can_focus: true});
        this._recordIcon = new St.Icon({style_class: 'record-bar-icon'});
        this._recordText = new St.Label({y_align: Clutter.ActorAlign.CENTER});
        const pill = new St.BoxLayout({style_class: 'record-bar-pill'});
        pill.add_child(this._recordIcon);
        pill.add_child(this._recordText);
        this._record.child = pill;
        this._record.connect('clicked', () => this._rec(this._state ? 'stop' : 'start'));
        this._pause = iconButton('media-playback-pause-symbolic');
        this._pause.connect('clicked', () => this._rec(this._state?.state === 'recording' ? 'pause' : 'resume'));
        this._open = iconButton('view-list-symbolic');
        this._open.accessible_name = 'Latest recordings';
        this._open.connect('clicked', () => this.menu.toggle());
        for (const [button, says] of [
            [this._record, () => this._state ? `Stop\n${describe(this._state)}` : 'Record from the best microphone plugged in'],
            [this._pause, () => this._pause.accessible_name],
            [this._open, () => 'Latest recordings, to transcribe and share'],
        ])
            strip.add_child(this._explained(button, says));
        this._label = new St.Label({style_class: 'dash-label record-bar-label'});
        this._label.hide();
        Main.layoutManager.addChrome(this._label);
        // The button explained, or about to be, and what says how.
        this._hinted = null;
        this._hintTimer = 0;

        this._panel = new St.BoxLayout({style_class: 'record-bar-panel', orientation: Clutter.Orientation.VERTICAL});
        this.menu.box.add_child(this._panel);
        this.menu.connect('open-state-changed', (_menu, open) => {
            this._open.checked = open;
            this._unhint();
            this._asking = null;
            this._picked.clear();
            this._fill();
            if (open)
                this._list();
        });
        this._recordings = null;
        // What scribe printed them as.
        this._listed = null;
        this._listError = null;
        // What the panel started and waits for, by the row's key.
        this._busy = new Map();
        this._picked = new Set();
        // The project whose share waits for its second click.
        this._asking = null;

        this._cancellable = new Gio.Cancellable();
        this._running = null;
        this._show(null);
        this._started = Gio.File.new_for_path(`${RUNTIME}/rec-started`)
            .monitor_file(Gio.FileMonitorFlags.NONE, null);
        this._started.connect('changed', (_m, _f, _o, event) => {
            if (event === Gio.FileMonitorEvent.CHANGES_DONE_HINT)
                this._follow();
        });
        this._follow();
    }

    // Connects to the recorder there is, in place of the one followed before.
    _follow() {
        this._link?.cancel();
        const link = this._link = new Gio.Cancellable();
        const gone = e => {
            if (!e?.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                this._show(null);
        };
        const address = Gio.UnixSocketAddress.new_with_type(
            new TextEncoder().encode(`rec:${RUNTIME}`), Gio.UnixSocketAddressType.ABSTRACT);
        new Gio.SocketClient({enable_proxy: false}).connect_async(address, link, (client, connected) => {
            let connection;
            try {
                connection = client.connect_finish(connected);
                connection.get_output_stream().write_all(new TextEncoder().encode('watch\n'), link);
            } catch (e) {
                gone(e);
                return;
            }
            const lines = new Gio.DataInputStream({base_stream: connection.get_input_stream()});
            const next = () => lines.read_line_async(GLib.PRIORITY_DEFAULT, link, (_lines, read) => {
                let state = null;
                try {
                    const [line] = lines.read_line_finish_utf8(read);
                    state = line === null ? null : JSON.parse(line);
                } catch (e) {
                    connection.close(null);
                    gone(e);
                    return;
                }
                if (state === null || state.state === 'stopped') {
                    connection.close(null);
                    gone();
                    return;
                }
                this._show(state);
                next();
            });
            next();
        });
    }

    _show(state) {
        this._state = state;
        const look = lookOf(state);
        this._record.style_class = `record-bar-button record-bar-${look}`;
        this._record.accessible_name = state ? 'Stop' : 'Record';
        this._recordIcon.icon_name = state ? 'media-playback-stop-symbolic' : 'audio-input-microphone-symbolic';
        this._recordText.text = !state ? '' : look === 'trouble' ? troubleOf(state) : length(state.seconds);
        this._recordText.visible = state !== null;
        const goes = !state || state.state === 'recording';
        this._pause.child.icon_name = goes ? 'media-playback-pause-symbolic' : 'media-playback-start-symbolic';
        this._pause.accessible_name = goes ? 'Pause' : 'Resume';
        this._pause.reactive = this._pause.can_focus = state !== null;
        this._showHint();
    }

    _rec(verb) {
        // The recorder says it stopped a moment before the stop returns: a click then is still that stop's.
        if (this._running === verb || (this._running === 'stop' && verb === 'start'))
            return;
        this._running = verb;
        pulse(this._record, true);
        run(['rec', verb], this._cancellable, (ok, _output, errors) => {
            if (this._running === verb) {
                this._running = null;
                pulse(this._record, false);
            }
            // A start that hears nothing succeeds, and the recorder itself says so.
            if (!ok || (verb === 'stop' && errors))
                Main.notify('Recording', reason(errors) || `rec ${verb} failed`);
        });
    }

    // The rows in keys wait until the list says what came of them.
    _list(keys = []) {
        run(['scribe', 'recordings', '--in', PROJECTS, '--last', `${LATEST}`, '--json'], this._cancellable, (ok, output, errors) => {
            // The same list again leaves the buttons alone: one drawn anew under a pressed pointer loses the click.
            if (ok && !keys.length && output === this._listed)
                return;
            this._listed = null;
            try {
                if (!ok)
                    throw new Error(reason(errors) || 'scribe recordings failed');
                this._recordings = JSON.parse(output);
                this._listed = output;
                this._listError = null;
            } catch (e) {
                this._listError = e.message;
            }
            for (const key of keys)
                this._busy.delete(key);
            this._fill();
        });
    }

    // Drawn anew at each change. The keyboard stays in the row it was in: on the same button, else on the last,
    // which is Cancel where a share asks; never on another row's, whose Enter would act on another recording.
    _fill() {
        const focus = global.stage.key_focus;
        const at = focus && this._panel.contains(focus) ? {name: focus.accessible_name, key: rowKey(focus)} : null;
        this._panel.destroy_all_children();
        this._drawRows();
        if (at) {
            const row = this._panel.get_children().find(line => line.rowKey === at.key);
            const buttons = row ? buttonsIn(row).filter(button => button.can_focus) : [];
            (buttons.find(button => button.accessible_name === at.name) ?? buttons.at(-1) ?? this.menu.actor).grab_key_focus();
        }
    }

    _drawRows() {
        if (this._listError || !this._recordings?.length) {
            this._panel.add_child(new St.Label({
                style_class: 'record-bar-quiet',
                text: this._listError ?? (this._recordings ? 'No recordings yet' : 'Looking for recordings…'),
            }));
            if (!this._recordings?.length)
                return;
        }
        const rows = rowsOf(this._recordings);
        const loose = rows.filter(row => !row.project && !this._busy.has(row.key));
        for (const key of this._picked) {
            if (!loose.some(row => row.key === key))
                this._picked.delete(key);
        }
        for (const row of rows)
            this._panel.add_child(this._draw(row, loose.length > 1));
        if (this._picked.size > 1) {
            const join = this._wordButton('document-edit-symbolic', `Transcribe ${this._picked.size} as one`,
                `One transcript of all, in the order they were made.\n${COSTS}`, () => this._transcribe([...this._picked]));
            join.add_style_class_name('record-bar-join');
            this._panel.add_child(join);
        }
    }

    _draw(row, picking) {
        const {project, key} = row;
        const line = new St.BoxLayout({style_class: 'record-bar-row'});
        line.rowKey = key;
        if (picking) {
            const picked = this._picked.has(key);
            const pick = iconButton(picked ? 'checkbox-checked-symbolic' : 'checkbox-symbolic');
            pick.accessible_name = `Pick ${row.when}`;
            pick.connect('clicked', () => {
                picked ? this._picked.delete(key) : this._picked.add(key);
                this._fill();
            });
            // Holds its place in a row that cannot be picked.
            if (project || this._busy.has(key)) {
                pick.opacity = 0;
                pick.reactive = pick.can_focus = false;
            }
            line.add_child(pick);
        }
        const text = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL, x_expand: true, y_align: Clutter.ActorAlign.CENTER});
        const when = new St.BoxLayout({style_class: 'record-bar-when'});
        when.add_child(new St.Label({text: row.when}));
        when.add_child(new St.Label({text: row.size, style_class: 'record-bar-quiet'}));
        text.add_child(when);
        if (project?.title) {
            const title = new St.Label({text: project.title, style_class: 'record-bar-quiet'});
            title.clutter_text.ellipsize = Pango.EllipsizeMode.END;
            text.add_child(title);
        }
        line.add_child(text);
        for (const button of this._steps(row))
            line.add_child(button);
        return line;
    }

    // What can be done with a row next.
    _steps({key, ids, project}) {
        const waits = [key, ...ids].map(k => this._busy.get(k)).find(Boolean) ?? (project?.making ? 'Transcribing…' : null);
        if (waits)
            return [new St.Label({text: waits, style_class: 'record-bar-quiet', y_align: Clutter.ActorAlign.CENTER})];
        if (!project?.report) {
            // A picked row goes with the others, through the button below them.
            if (this._picked.size > 1 && this._picked.has(key))
                return [];
            return [this._wordButton('document-edit-symbolic', 'Transcribe', COSTS, () => this._transcribe(ids, project))];
        }
        if (this._asking === key) {
            // Cancel stands where Share stood, so a double click puts nothing online.
            const yes = this._wordButton('document-send-symbolic', 'Put online with audio?',
                'Whoever has the link can read the report and hear the recording.', () => this._share(key, project));
            yes.add_style_class_name('record-bar-hot');
            return [yes, this._wordButton('window-close-symbolic', 'Cancel', 'Nothing goes online.', () => this._ask(null))];
        }
        const open = this._wordButton('document-open-symbolic', 'Open', 'The report, in the browser.', () => {
            this.menu.close();
            Gio.AppInfo.launch_default_for_uri(GLib.filename_to_uri(project.report, null), global.create_app_launch_context(0, -1));
        });
        if (!project.link)
            return [open, this._wordButton('document-send-symbolic', 'Share', 'Asks once more, then puts the report online and copies its link.', () => this._ask(key))];
        return [open, this._wordButton('edit-copy-symbolic', 'Copy link', 'The report is online already.', () => {
            copy(project.link);
            this.menu.close();
            Main.notify('Link copied', project.link);
        })];
    }

    _ask(key) {
        this._asking = key;
        this._fill();
    }

    // A project that is there already, its make failed or never run, is made again as it stands.
    _transcribe(ids, project = null) {
        const keys = project ? [project.folder] : ids;
        this._wait(keys, 'Starting…');
        this._picked.clear();
        const make = folder => run(['scribe', 'make', folder, '--background'], this._cancellable, (ok, _output, errors) =>
            this._came(keys, ok, 'Transcription not started', errors));
        if (project) {
            make(project.folder);
            return;
        }
        run(['scribe', 'new', ...ids, '--in', PROJECTS, '--me', ME], this._cancellable, (ok, output, errors) => {
            if (ok)
                make(output.trim());
            else
                this._came(keys, false, 'Transcription not started', errors);
        });
    }

    _share(key, project) {
        this._asking = null;
        this._wait([key], 'Putting online…');
        run(['scribe', 'share', project.folder], this._cancellable, (ok, output, errors) => {
            if (ok) {
                const link = output.trim().split('\n').pop();
                copy(link);
                Main.notify('Report online, link copied', link);
            }
            this._came([key], ok, 'Report not put online', errors);
        });
    }

    _wait(keys, what) {
        for (const key of keys)
            this._busy.set(key, what);
        this._fill();
    }

    _came(keys, ok, failed, errors) {
        if (!ok)
            Main.notify(failed, reason(errors));
        this._list(keys);
    }

    _wordButton(icon, text, hint, clicked) {
        const button = wordButton(icon, text);
        button.connect('clicked', clicked);
        return this._explained(button, () => hint);
    }

    // The button, with a tooltip of what says() gives.
    _explained(button, says) {
        const on = delay => {
            this._unhint();
            this._hintTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, delay, () => {
                this._hintTimer = 0;
                this._showHint();
                return GLib.SOURCE_REMOVE;
            });
            this._hinted = {button, says};
        };
        const off = () => {
            if (this._hinted?.button === button)
                this._unhint();
        };
        button.connect('notify::hover', () => button.hover ? on(HOVER_MS) : off());
        button.connect('key-focus-in', () => on(FOCUS_MS));
        button.connect('key-focus-out', off);
        button.connect('destroy', off);
        return button;
    }

    _unhint() {
        if (this._hintTimer)
            GLib.source_remove(this._hintTimer);
        this._hintTimer = 0;
        this._hinted = null;
        this._label.hide();
    }

    _showHint() {
        if (!this._hinted || this._hintTimer)
            return;
        const {button, says} = this._hinted;
        this._label.text = says();
        // The open panel lies above it otherwise.
        this._label.get_parent().set_child_above_sibling(this._label, null);
        this._label.show();
        const [x, y] = button.get_transformed_position();
        const [width, height] = button.get_transformed_size();
        this._label.set_position(
            Math.clamp(Math.floor(x + (width - this._label.width) / 2), 0, global.stage.width - this._label.width),
            Math.floor(y + height + 6));
    }

    _onDestroy() {
        this._cancellable.cancel();
        this._link.cancel();
        this._started.cancel();
        // The buttons go first: each takes its tooltip down.
        this._panel.destroy();
        this.destroy_all_children();
        this._unhint();
        this._label.destroy();
        super._onDestroy();
    }
});

function lookOf(state) {
    if (!state)
        return 'idle';
    if (state.state === 'paused')
        return 'paused';
    return state.state === 'recording' && !state.silent ? 'recording' : 'trouble';
}

function troubleOf({state, muted}) {
    return {'microphone-gone': 'no microphone', 'ffmpeg-failed': 'not saving'}[state] ?? (muted ? 'muted' : 'no sound');
}

function describe(state) {
    const so_far = `${length(state.seconds)} so far, from ${state.microphone}`;
    switch (state.state) {
    case 'paused':
        return `Paused, ${so_far}`;
    case 'microphone-gone':
        return `The microphone went away: plug it back in and resume\n${so_far}`;
    case 'ffmpeg-failed':
        return `ffmpeg stopped writing: is the disk full?\n${so_far}`;
    }
    if (!state.silent)
        return `Recording, ${so_far}`;
    return `${state.muted ? 'The microphone is muted: pause and resume unmute it' : 'The microphone sends no sound'}\n${so_far}`;
}

function length(seconds) {
    const minutes = Math.floor(seconds / 60);
    return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

// One row for each recording in no project, and one for each project; without
// what is still being recorded, which the bar shows.
function rowsOf(recordings) {
    const rows = new Map();
    for (const recording of recordings.filter(r => r.end || r.project)) {
        const key = recording.project?.folder ?? recording.id;
        rows.set(key, [...rows.get(key) ?? [], recording]);
    }
    return [...rows].map(([key, of]) => {
        const {project} = of[0];
        const count = new Set(project?.recordings.map(line => line.split('#')[0])).size || 1;
        // Known where the list holds all of them, and the project takes each whole.
        const whole = count === of.length && !project?.recordings.some(line => line.includes('#'));
        const size = [count > 1 && `${count} recordings`, whole && length(of.reduce((sum, r) => sum + r.seconds, 0))];
        return {
            key, project,
            ids: of.map(r => r.id),
            when: day(new Date(of.at(-1).start)),
            size: size.filter(Boolean).join(', '),
        };
    });
}

function day(date) {
    const midnight = new Date();
    midnight.setHours(0, 0, 0, 0);
    const ago = Math.ceil((midnight - date) / 86400000);
    const name = ago <= 0 ? 'Today' : ago === 1 ? 'Yesterday'
        : date.toLocaleDateString('en-GB', {weekday: 'short', day: 'numeric', month: 'short'}).replace(',', '');
    return `${name} ${date.toLocaleTimeString('en-GB', {hour: '2-digit', minute: '2-digit'})}`;
}

function iconButton(icon) {
    return new St.Button({
        style_class: 'record-bar-button',
        child: new St.Icon({icon_name: icon, style_class: 'record-bar-icon'}),
        can_focus: true,
    });
}

function wordButton(icon, text) {
    const box = new St.BoxLayout({style_class: 'record-bar-pill'});
    box.add_child(new St.Icon({icon_name: icon, style_class: 'record-bar-icon'}));
    box.add_child(new St.Label({text, y_align: Clutter.ActorAlign.CENTER}));
    return new St.Button({
        style_class: 'record-bar-word', child: box, can_focus: true, accessible_name: text,
        y_align: Clutter.ActorAlign.CENTER,
    });
}

function rowKey(actor) {
    return actor.rowKey ?? (actor.get_parent() ? rowKey(actor.get_parent()) : null);
}

function buttonsIn(actor) {
    return actor instanceof St.Button ? [actor] : actor.get_children().flatMap(buttonsIn);
}

function copy(text) {
    St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, text);
}

// The line that says why a command failed.
function reason(errors) {
    return errors.trim().split('\n').pop();
}

function pulse(actor, on) {
    actor.remove_transition('opacity');
    actor.opacity = 255;
    if (on) {
        actor.ease({
            opacity: 110,
            duration: 700,
            mode: Clutter.AnimationMode.EASE_IN_OUT_SINE,
            autoReverse: true,
            repeatCount: -1,
        });
    }
}

// Calls back with whether argv succeeded and what it printed on each stream;
// never on a cancelled run.
function run(argv, cancellable, done) {
    const launcher = new Gio.SubprocessLauncher({flags: Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE});
    launcher.setenv('PATH', PATH, true);
    let proc;
    try {
        // The launcher looks the program up on the shell's PATH, env on ours.
        proc = launcher.spawnv(['env', ...argv]);
    } catch (e) {
        done(false, '', e.message);
        return;
    }
    proc.communicate_utf8_async(null, cancellable, (p, result) => {
        try {
            const [, output, errors] = p.communicate_utf8_finish(result);
            done(p.get_successful(), output ?? '', errors ?? '');
        } catch (e) {
            if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                done(false, '', e.message);
        }
    });
}

export default class RecordBarExtension extends Extension {
    enable() {
        this._bar = new RecordBar();
        Main.panel.addToStatusArea(this.uuid, this._bar, 0, 'right');
    }

    disable() {
        this._bar.destroy();
        this._bar = null;
    }
}

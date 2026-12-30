// The record bar: dictate through `dictate`, and record, pause and stop `rec`,
// from the top bar; and a panel with the latest dictations to copy, and the
// latest recordings to take on through `scribe`. What the two do is streamed
// over their sockets (`dictate --help`, `rec --help`), whoever started them.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Pango from 'gi://Pango';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

const HOME = GLib.get_home_dir();
const RUNTIME = GLib.get_user_runtime_dir();
// There while the switch is on; dictate reads it (`dictate --help`).
const CLEAN = `${GLib.get_user_state_dir()}/dictate/clean`;
const PROJECTS = `${HOME}/Documents/scribe`;
const ME = 'Max';
const LATEST = 8;
const LATEST_DICTATIONS = 5;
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
const COSTS = 'Makes the transcript, notes and a report.\nThe transcription is paid by the hour, and once; each side of a call counts.';

const RecordBar = GObject.registerClass(
class RecordBar extends PanelMenu.Button {
    _init() {
        super._init(0.5, 'Dictation and recording');
        // The buttons inside answer the pointer; the panel button around them
        // would light up as one piece.
        this.reactive = false;
        this.track_hover = false;
        this.can_focus = false;

        const strip = new St.BoxLayout({style_class: 'record-bar', y_align: Clutter.ActorAlign.CENTER});
        this.add_child(strip);
        this._noUms = new St.Button({style_class: 'record-bar-button record-bar-no-ums', label: 'No ums', can_focus: true});
        this._noUms.connect('clicked', () => this._setClean(false));
        // Left of the dictation button, which so keeps its place as this one comes and goes.
        this._cancel = iconButton('window-close-symbolic');
        this._cancel.accessible_name = 'Cancel dictation';
        this._cancel.connect('clicked', () => run(['dictate', 'cancel'], this._cancellable, () => {}));
        [this._dictate, this._dictateIcon, this._dictateText] = stateButton();
        this._dictate.connect('clicked', () => this._toggleDictation());
        [this._record, this._recordIcon, this._recordText] = stateButton();
        this._record.connect('clicked', () => this._rec(this._state ? 'stop' : 'start'));
        // Lit while a recording takes the computer's sound too, amber until the computer played any; dim while one does not.
        this._call = iconButton('audio-headphones-symbolic');
        this._call.connect('clicked', () => this._rec('start', '--computer'));
        this._pause = iconButton('media-playback-pause-symbolic');
        this._pause.connect('clicked', () => this._rec(this._state?.state === 'recording' ? 'pause' : 'resume'));
        this._open = iconButton('view-list-symbolic');
        this._open.accessible_name = 'Latest dictations and recordings';
        this._open.connect('clicked', () => this.menu.toggle());
        for (const [button, says] of [
            [this._noUms, () => 'Dictations leave out "um"s and repeated words\nA click keeps every word again.'],
            [this._cancel, () => 'Cancel\nNothing is sent; the sound is kept.'],
            [this._dictate, () => this._dictationHint()],
            [this._record, () => this._state ? `Stop\n${describe(this._state)}` : 'Record from the best microphone plugged in'],
            [this._call, () => 'Record a call, with headphones on\nThe microphone, and apart from it what the computer plays.'],
            [this._pause, () => this._pause.accessible_name],
            [this._open, () => 'Latest dictations, to copy, and recordings, to transcribe and share'],
        ])
            strip.add_child(this._explained(button, says));
        this._label = new St.Label({style_class: 'dash-label record-bar-label'});
        this._label.hide();
        Main.layoutManager.addChrome(this._label);
        // The button explained, or about to be, and what says how.
        this._hinted = null;
        this._hintTimer = 0;

        this._switch = new PopupMenu.Switch(false);
        const line = new St.BoxLayout({style_class: 'record-bar-row', x_expand: true});
        line.add_child(new St.Label({text: 'Leave out "um"s and repeated words', x_expand: true, y_align: Clutter.ActorAlign.CENTER}));
        line.add_child(this._switch);
        this._clean = new St.Button({
            style_class: 'record-bar-switch', child: line, can_focus: true, x_expand: true, toggle_mode: true,
            accessible_name: 'Leave out "um"s and repeated words',
        });
        this._clean.connect('clicked', () => this._setClean(this._clean.checked));
        this.menu.box.add_child(this._explained(this._clean, () => 'For a text that goes to a person. Off, a dictation keeps every word as spoken.'));

        this._panel = new St.BoxLayout({style_class: 'record-bar-panel', orientation: Clutter.Orientation.VERTICAL});
        this.menu.box.add_child(this._panel);
        this.menu.connect('open-state-changed', (_menu, open) => {
            this._open.checked = open;
            this._unhint();
            this._asking = null;
            this._picked.clear();
            this._again = {of: '', seconds: 0};
            this._fill();
            if (open) {
                // The panel shows the failed one, and why.
                this._showDictation(null);
                this._listDictations();
                this._list();
            }
        });
        this._dictations = [];
        this._dictationsListed = null;
        this._recordings = null;
        // What scribe printed them as.
        this._listed = null;
        this._listError = null;
        // What the panel started and waits for, by the row's key.
        this._busy = new Map();
        this._picked = new Set();
        // How many seconds of the picked transcripts' audio would be paid for a second time; null until scribe has said.
        this._again = {of: '', seconds: 0};
        // The project whose share waits for its second click.
        this._asking = null;

        this._cancellable = new Gio.Cancellable();
        this._running = null;
        this._show(null);
        // The last state of each dictation that has not ended: one can listen while others wait for their text.
        this._dictating = new Set();
        this._unwritten = null;
        this._starting = false;
        this._showDictation(null);
        this._monitors = [
            onStart('rec', () => this._follow()),
            onStart('dictate', why => why ? this._dictationFailed('Failed', why) : this._followDictation()),
            this._watchClean(),
        ];
        this._follow();
        this._followDictation();
    }

    // Connects to the recorder there is, in place of the one followed before.
    _follow() {
        this._link?.cancel();
        this._link = new Gio.Cancellable();
        follow('rec', this._link, state => this._show(state.state === 'stopped' ? null : state), () => this._show(null));
    }

    _followDictation() {
        let last = null;
        const goesOn = () => ['listening', 'waiting'].includes(last?.state);
        follow('dictate', this._cancellable, state => {
            this._dictating.delete(last);
            last = state;
            if (goesOn())
                this._dictating.add(last);
            else
                this._dictated(last);
            this._showDictation(last.state === 'listening' ? null : this._unwritten);
        }, () => {
            if (!goesOn())
                return;
            this._dictating.delete(last);
            this._dictationFailed('Failed', 'The dictation was cut off; its sound is kept');
        });
    }

    _dictated({state, text, why}) {
        if (text)
            copy(text);
        if (state === 'failed')
            this._dictationFailed('Failed', why);
        else if (state === 'done' && !text)
            this._dictationFailed('Nothing heard', why);
        else if (why)
            Main.notify('Dictation', why);
        if (this.menu.isOpen)
            this._listDictations();
    }

    _dictationFailed(text, why) {
        Main.notify('Dictation', why);
        this._showDictation({text, why});
    }

    _watchClean() {
        // GLib looks for a missing folder every few seconds, and gets told of a missing file.
        GLib.mkdir_with_parents(GLib.path_get_dirname(CLEAN), 0o755);
        const monitor = Gio.File.new_for_path(CLEAN).monitor_file(Gio.FileMonitorFlags.NONE, null);
        monitor.connect('changed', () => this._showClean());
        this._showClean();
        return monitor;
    }

    _setClean(on) {
        if (on) {
            GLib.file_set_contents(CLEAN, '');
        } else {
            GLib.unlink(CLEAN);
        }
        this._showClean();
    }

    _showClean() {
        this._noUms.visible = this._switch.state = this._clean.checked = GLib.file_test(CLEAN, GLib.FileTest.EXISTS);
    }

    _toggleDictation() {
        if (this._listening()) {
            // What comes of it is told over the socket.
            run(['dictate', 'stop'], this._cancellable, () => {});
            return;
        }
        // The second click of a double click is still this start's.
        if (this._starting)
            return;
        this._starting = true;
        this._showDictation(null);
        pulse(this._dictate, true);
        run(['dictate', 'start'], this._cancellable, (ok, _output, errors) => {
            this._starting = false;
            pulse(this._dictate, false);
            // Its file has told of a start that failed; a dictate that cannot run at all wrote none.
            if (!ok && !this._unwritten)
                this._dictationFailed('Failed', reason(errors) || 'dictate start failed');
        });
    }

    _listening() {
        return [...this._dictating].some(({state}) => state === 'listening');
    }

    // Shows what the dictations do, and where none does anything, the failed one.
    _showDictation(unwritten) {
        this._unwritten = unwritten;
        const listening = this._listening();
        const look = listening ? 'listening' : this._dictating.size ? 'waiting' : unwritten ? 'unwritten' : 'idle';
        this._dictate.style_class = `record-bar-button record-bar-${look}`;
        this._dictate.accessible_name = listening ? 'Stop dictation' : 'Dictate';
        this._dictateIcon.icon_name = {
            listening: 'media-playback-stop-symbolic', waiting: 'content-loading-symbolic', unwritten: 'dialog-warning-symbolic',
        }[look] ?? 'insert-text-symbolic';
        this._dictateText.text = {listening: 'Listening', waiting: 'Writing', unwritten: unwritten?.text}[look] ?? '';
        this._dictateText.visible = look !== 'idle';
        this._cancel.visible = listening;
        this._showHint();
    }

    _dictationHint() {
        if (this._listening())
            return 'Stop, and have the text in the clipboard';
        const again = 'Dictate: a click starts it, the next puts the text in the clipboard';
        if (this._dictating.size)
            return `The text goes to the clipboard once it is there\n${again}`;
        return this._unwritten ? `${this._unwritten.why}\n${again}` : again;
    }

    _show(state) {
        this._state = state;
        const look = lookOf(state);
        this._record.style_class = `record-bar-button record-bar-${look}`;
        this._record.accessible_name = state ? 'Stop' : 'Record';
        this._recordIcon.icon_name = state ? 'media-playback-stop-symbolic' : 'audio-input-microphone-symbolic';
        this._recordText.text = !state ? '' : look === 'trouble' ? troubleOf(state) : length(state.seconds);
        this._recordText.visible = state !== null;
        const both = ['heard', 'unheard'].includes(state?.computer);
        this._call.accessible_name = !state ? 'Record a call' : both ? 'The computer\'s sound is recorded too' : 'The computer\'s sound is not recorded';
        this._call.style_class = `record-bar-button${both ? ` record-bar-both-${state.computer}` : ''}`;
        this._call.reactive = this._call.can_focus = !state;
        const goes = !state || state.state === 'recording';
        this._pause.child.icon_name = goes ? 'media-playback-pause-symbolic' : 'media-playback-start-symbolic';
        this._pause.accessible_name = goes ? 'Pause' : 'Resume';
        this._pause.reactive = this._pause.can_focus = state !== null;
        this._showHint();
    }

    _rec(verb, ...options) {
        // The recorder says it stopped a moment before the stop returns: a click then is still that stop's.
        if (this._running === verb || (this._running === 'stop' && verb === 'start'))
            return;
        this._running = verb;
        pulse(this._record, true);
        run(['rec', verb, ...options], this._cancellable, (ok, _output, errors) => {
            if (this._running === verb) {
                this._running = null;
                pulse(this._record, false);
            }
            // A start that hears nothing succeeds, and the recorder itself says so.
            if (!ok || (verb === 'stop' && errors))
                Main.notify('Recording', reason(errors) || `rec ${verb} failed`);
        });
    }

    // Where nothing changed, the buttons stay as they are: _list says why.
    _listDictations(sent = null) {
        run(['dictate', 'ls', '--last', `${LATEST_DICTATIONS}`, '--json'], this._cancellable, (ok, output, errors) => {
            if (ok && !sent && output === this._dictationsListed)
                return;
            this._busy.delete(sent);
            this._dictationsListed = ok ? output : null;
            this._dictations = ok ? JSON.parse(output) : [{id: 'none', state: 'unlisted', why: reason(errors) || 'dictate ls failed'}];
            this._fill();
        });
    }

    // In the switch's style unless one is given.
    _send(id, style = null) {
        this._wait([id], 'Writing…');
        run(['dictate', 'send', id, ...style ? ['--style', style] : []], this._cancellable, (ok, output, errors) => {
            if (ok)
                copy(output.replace(/\n$/, ''));
            else
                Main.notify('Dictation', reason(errors));
            this._listDictations(id);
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
        // One that still runs shows in the bar.
        for (const dictation of this._dictations.filter(({id, state}) => state !== 'running' || this._busy.has(id)))
            this._panel.add_child(this._drawDictation(dictation));
        if (this._panel.get_n_children())
            this._panel.add_child(new St.Widget({style_class: 'record-bar-line', x_expand: true}));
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
        const free = rows.filter(row => row.finished && !this._waits(row));
        for (const key of this._picked) {
            if (!free.some(row => row.key === key))
                this._picked.delete(key);
        }
        for (const row of rows)
            this._panel.add_child(this._draw(row, free.length > 1, free.includes(row)));
        if (this._picked.size > 1)
            this._panel.add_child(this._drawJoin([...this._picked].map(key => free.find(row => row.key === key))));
    }

    _drawJoin(rows) {
        const lines = rows.flatMap(row => row.lines);
        const quiet = text => new St.Label({text, style_class: 'record-bar-quiet record-bar-join'});
        if (rows.some(row => lines.every(line => row.lines.includes(line))))
            return quiet('One of these holds all of them already');
        const again = this._paidAgain(rows.filter(({project}) => project).map(({key}) => key));
        if (again === null)
            return quiet('Looking for what was transcribed before…');
        const text = again ? `, ${length(Math.max(again, 60))} paid again` : '';
        const join = this._wordButton('document-edit-symbolic', `Transcribe ${rows.length} as one${text}`,
            `One transcript of all, in the order they were made. Earlier transcripts stay as they are.\n${
                again ? 'What was heard before is not kept, so it is paid for a second time.' : COSTS}`,
            () => this._transcribe(rows.map(({key}) => key), lines));
        join.add_style_class_name('record-bar-join');
        return join;
    }

    _paidAgain(folders) {
        const of = folders.join(' ');
        if (this._again.of === of)
            return this._again.seconds;
        this._again = {of, seconds: folders.length ? null : 0};
        if (folders.length) {
            run(['scribe', 'paid-again', ...folders], this._cancellable, (ok, output, errors) => {
                if (this._again.of !== of)
                    return;
                this._again = ok ? {of, seconds: Number(output)} : {of: '', seconds: 0};
                if (!ok) {
                    this._picked.clear();
                    Main.notify('Recordings not joined', reason(errors));
                }
                this._fill();
            });
        }
        return this._again.seconds;
    }

    _drawDictation({id, start, text, style, state, why}) {
        const line = new St.BoxLayout({style_class: 'record-bar-row'});
        line.rowKey = id;
        const center = {y_align: Clutter.ActorAlign.CENTER};
        if (start)
            line.add_child(new St.Label({text: day(new Date(start)), style_class: 'record-bar-quiet', ...center}));
        const said = new St.Label({
            text: text ? text.replace(/\s+/g, ' ') : why ?? '', style_class: text ? '' : 'record-bar-quiet', x_expand: true, ...center,
        });
        said.clutter_text.ellipsize = Pango.EllipsizeMode.END;
        line.add_child(said);
        if (this._busy.has(id)) {
            line.add_child(new St.Label({text: this._busy.get(id), style_class: 'record-bar-quiet', ...center}));
        } else if (text || style === 'clean') { // a clean one is empty where nothing but "um" was said
            line.add_child(this._otherStyle(id, style));
            if (text) {
                line.add_child(this._wordButton('edit-copy-symbolic', 'Copy', 'All of its text.', () => {
                    copy(text);
                    this.menu.close();
                }));
            }
        } else if (state === 'failed') {
            line.add_child(this._wordButton('view-refresh-symbolic', 'Send again', 'Its sound is kept. The text goes to the clipboard.', () => this._send(id)));
        }
        return line;
    }

    _otherStyle(id, style) {
        const [name, says, other] = style === 'clean'
            ? ['Every word', 'with every word as spoken', 'verbatim'] : ['Drop ums', 'without "um"s and repeated words', 'clean'];
        return this._wordButton('view-refresh-symbolic', name, `Written again from its sound, ${says}.\nThe text goes to the clipboard.`,
            () => this._send(id, other));
    }

    _draw(row, picking, free) {
        const {project, key} = row;
        const line = new St.BoxLayout({style_class: 'record-bar-row'});
        line.rowKey = key;
        if (picking) {
            const picked = this._picked.has(key);
            const pick = iconButton(picked ? 'checkbox-checked-symbolic' : 'checkbox-symbolic');
            pick.accessible_name = `Pick ${[row.when, project?.title].filter(Boolean).join(', ')}`;
            pick.connect('clicked', () => {
                picked ? this._picked.delete(key) : this._picked.add(key);
                this._fill();
            });
            // Holds its place in a row that cannot be picked.
            if (!free) {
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

    // What a row waits for, if anything.
    _waits({key, ids, project}) {
        return [key, ...ids].map(k => this._busy.get(k)).find(Boolean) ?? (project?.making ? 'Transcribing…' : null);
    }

    // What can be done with a row next.
    _steps(row) {
        const {key, ids, project} = row;
        const waits = this._waits(row);
        if (waits)
            return [new St.Label({text: waits, style_class: 'record-bar-quiet', y_align: Clutter.ActorAlign.CENTER})];
        if (!project?.report) {
            // A picked row goes with the others, through the button below them.
            if (this._picked.size > 1 && this._picked.has(key))
                return [];
            return [this._wordButton('document-edit-symbolic', 'Transcribe', COSTS, () => this._transcribe([key], ids, project))];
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
    _transcribe(keys, lines, project = null) {
        this._wait(keys, 'Starting…');
        this._picked.clear();
        const make = folder => run(['scribe', 'make', folder, '--background'], this._cancellable, (ok, _output, errors) =>
            this._came(keys, ok, 'Transcription not started', errors));
        if (project) {
            make(project.folder);
            return;
        }
        run(['scribe', 'new', ...lines, '--in', PROJECTS, '--me', ME], this._cancellable, (ok, output, errors) => {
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
        for (const monitor of this._monitors)
            monitor.cancel();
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
    return state.state === 'recording' && !state.silent && state.computer !== 'lost' ? 'recording' : 'trouble';
}

function troubleOf({state, silent, muted}) {
    return {'microphone-gone': 'no microphone', 'ffmpeg-failed': 'not saving'}[state] ?? (muted ? 'muted' : silent ? 'no sound' : 'one side only');
}

function describe(state) {
    const so_far = `${length(state.seconds)} so far, from ${state.microphone}${state.computer ? ' and the computer' : ''}`;
    switch (state.state) {
    case 'paused':
        return `Paused, ${so_far}`;
    case 'microphone-gone':
        return `The microphone went away: plug it back in and resume\n${so_far}`;
    case 'ffmpeg-failed':
        return `ffmpeg stopped writing: is the disk full?\n${so_far}`;
    }
    if (!state.silent) {
        return {
            lost: `The computer's sound is no longer recorded: pause and resume take it again\n${so_far}`,
            unheard: `Recording, ${so_far}\nThe computer has played nothing yet`,
        }[state.computer] ?? `Recording, ${so_far}`;
    }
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
    for (const recording of recordings.filter(r => r.end || r.projects.length)) {
        for (const project of recording.projects.length ? recording.projects : [null]) {
            const key = project?.folder ?? recording.id;
            rows.set(key, {project, of: [...rows.get(key)?.of ?? [], recording]});
        }
    }
    return [...rows].map(([key, {project, of}]) => {
        const count = new Set(project?.recordings.map(line => line.split('#')[0])).size || 1;
        // Known where the list holds all of them, and the project takes each whole.
        const whole = count === of.length && !project?.recordings.some(line => line.includes('#'));
        const size = [count > 1 && `${count} recordings`, whole && length(of.reduce((sum, r) => sum + r.seconds, 0))];
        return {
            key, project,
            ids: of.map(r => r.id),
            // As a project lists them, stretches included.
            lines: project?.recordings ?? of.map(r => r.id),
            finished: of.every(r => r.end),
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

// A button that shows a state: an icon, and a text beside it.
function stateButton() {
    const icon = new St.Icon({style_class: 'record-bar-icon'});
    const text = new St.Label({y_align: Clutter.ActorAlign.CENTER});
    const pill = new St.BoxLayout({style_class: 'record-bar-pill'});
    pill.add_child(icon);
    pill.add_child(text);
    return [new St.Button({can_focus: true, child: pill}), icon, text];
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
    return errors.trim().split('\n').pop().replace(/^dictate: /, '');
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

// Calls back at each start of the program, with what it wrote into its file for that.
function onStart(program, started) {
    const file = Gio.File.new_for_path(`${RUNTIME}/${program}-started`);
    const monitor = file.monitor_file(Gio.FileMonitorFlags.NONE, null);
    monitor.connect('changed', (_m, _f, _o, event) => {
        if (event === Gio.FileMonitorEvent.CHANGES_DONE_HINT)
            started(new TextDecoder().decode(file.load_contents(null)[1]));
    });
    return monitor;
}

// Calls back with each state the program that runs streams, and once when it
// ends or none runs; no more once cancelled.
function follow(program, cancellable, told, gone) {
    const over = e => {
        if (!e?.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
            gone();
    };
    const address = Gio.UnixSocketAddress.new_with_type(
        new TextEncoder().encode(`${program}:${RUNTIME}`), Gio.UnixSocketAddressType.ABSTRACT);
    new Gio.SocketClient({enable_proxy: false}).connect_async(address, cancellable, (client, connected) => {
        let connection;
        try {
            connection = client.connect_finish(connected);
            connection.get_output_stream().write_all(new TextEncoder().encode('watch\n'), cancellable);
        } catch (e) {
            over(e);
            return;
        }
        const lines = new Gio.DataInputStream({base_stream: connection.get_input_stream()});
        const next = () => lines.read_line_async(GLib.PRIORITY_DEFAULT, cancellable, (_lines, read) => {
            let state = null;
            try {
                const [line] = lines.read_line_finish_utf8(read);
                state = line === null ? null : JSON.parse(line);
            } catch (e) {
                connection.close(null);
                over(e);
                return;
            }
            if (state === null) {
                connection.close(null);
                over();
                return;
            }
            told(state);
            next();
        });
        next();
    });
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

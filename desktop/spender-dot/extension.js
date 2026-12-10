// The spender dot: the quota spender on pc, as `quota-spender watch` streams
// its state over ssh (`quota-spender --help` has the modes and the fields). A
// click pauses it from starting jobs, a right click also stops the running
// ones, and a click on a paused dot resumes it.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';

const SPENDER = ['ssh', '-o', 'BatchMode=yes', '-o', 'ServerAliveInterval=30', 'pc', 'bin/quota-spender'];
const MODES = ['idle', 'armed', 'spending', 'paused'];
// No event says pc is back after the stream broke, beyond a change of network.
const RETRY_SECONDS = 60;

const Dot = GObject.registerClass(
class Dot extends PanelMenu.Button {
    _init() {
        super._init(0.5, 'Quota spender', true);
        this._dot = new St.Widget({style_class: 'spender-dot', y_align: Clutter.ActorAlign.CENTER});
        this.add_child(this._dot);

        this._label = new St.Label({style_class: 'dash-label spender-dot-label'});
        this._label.hide();
        Main.layoutManager.addChrome(this._label);
        this.connect('notify::hover', () => this._updateLabel());

        const click = new Clutter.ClickGesture({required_button: 0});
        click.connect('recognize', () => this._click(click.get_button()));
        this.add_action(click);

        this._cancellable = new Gio.Cancellable();
        this._network = Gio.NetworkMonitor.get_default().connect('network-changed', () => {
            if (!this._watch)
                this._follow();
        });
        this._retry = 0;
        this._shown = {mode: 'unknown', error: 'not reached pc yet'};
        this._show(this._shown);
        this._follow();
    }

    // One `watch` at a time: a new one replaces the stream that broke or went stale.
    _follow() {
        if (this._retry)
            GLib.source_remove(this._retry);
        this._retry = 0;
        this._watch?.force_exit();
        let proc;
        try {
            proc = Gio.Subprocess.new([...SPENDER, 'watch'],
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE);
        } catch (e) {
            this._lost(e.message);
            return;
        }
        this._watch = proc;
        const lines = new Gio.DataInputStream({base_stream: proc.get_stdout_pipe()});
        const next = () => lines.read_line_async(GLib.PRIORITY_DEFAULT, this._cancellable, (stream, result) => {
            let line;
            try {
                [line] = stream.read_line_finish_utf8(result);
            } catch (e) {
                if (e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                    return;
                line = null;
            }
            if (this._watch !== proc)
                return;
            if (line === null) {
                this._lost('the stream from pc ended');
                return;
            }
            try {
                this._show(JSON.parse(line));
            } catch {
                // a line that is not the state is skipped
            }
            next();
        });
        next();
    }

    _lost(why) {
        this._watch = null;
        this._show({mode: 'unknown', error: `${why}; trying again in a minute`});
        this._retry = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, RETRY_SECONDS, () => {
            this._retry = 0;
            this._follow();
            return GLib.SOURCE_REMOVE;
        });
    }

    _show(shown) {
        this._shown = shown;
        const mode = MODES.includes(shown.mode) ? shown.mode : shown.mode === 'off' ? 'idle' : 'unknown';
        this._dot.style_class = `spender-dot spender-dot-${mode}`;
        this._updateLabel();
    }

    // Primary click: pause starting, or resume a paused spender. Secondary
    // click: pause and stop what runs.
    _click(button) {
        const {mode, pause} = this._shown;
        if (!MODES.includes(mode) && !pause)
            return;
        if (button === Clutter.BUTTON_SECONDARY && pause !== 'run')
            this._run(['pause', 'run']);
        else if (pause)
            this._run(['resume']);
        else
            this._run(['pause', 'spawn']);
    }

    _run(args) {
        let proc;
        try {
            proc = Gio.Subprocess.new([...SPENDER, ...args],
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE);
        } catch (e) {
            Main.notify('Quota spender', `${args.join(' ')}: ${e.message}`);
            return;
        }
        proc.communicate_utf8_async(null, this._cancellable, (p, result) => {
            let output = '';
            try {
                [, output] = p.communicate_utf8_finish(result);
            } catch (e) {
                if (e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                    return;
                output = e.message;
            }
            if (!p.get_successful())
                Main.notify('Quota spender', output.trim().split('\n').pop() || `${args.join(' ')} failed`);
        });
    }

    _updateLabel() {
        if (!this.hover) {
            this._label.hide();
            return;
        }
        this._label.text = describe(this._shown);
        this._label.show();
        const [x, y] = this.get_transformed_position();
        const [width, height] = this.get_transformed_size();
        const labelX = Math.floor(x + (width - this._label.width) / 2);
        this._label.set_position(
            Math.clamp(labelX, 0, global.stage.width - this._label.width),
            Math.floor(y + height + 4));
    }

    _onDestroy() {
        this._cancellable.cancel();
        this._watch?.force_exit();
        if (this._retry)
            GLib.source_remove(this._retry);
        Gio.NetworkMonitor.get_default().disconnect(this._network);
        this._label.destroy();
        super._onDestroy();
    }
});

const SAYS = {
    off: 'not running on pc',
    unknown: 'unknown',
    idle: 'idle: the reset is more than a day off',
    armed: 'armed: on or past the line',
    spending: 'spending',
};

// The hover detail; the hub's rail shows the same (bin/container-hub.html, spenderLine).
function describe({mode, pause, used, line, gap, jobs, stopped, burn, error}) {
    const lines = [mode === 'paused'
        ? `paused: ${pause === 'run' ? 'no job starts or runs' : 'no job starts; running ones finish'}`
        : SAYS[mode] ?? mode];
    if (typeof used === 'number')
        lines.push(`week ${used}% used` + (typeof line === 'number' ? `, line ${line.toFixed(1)}%, gap ${gap.toFixed(1)} points` : ''));
    if (burn)
        lines.push(`burn ${burn.used} points/h` + (burn.spender === null ? '' : `: spender ${burn.spender}, max ${burn.max}`));
    for (const j of jobs ?? [])
        lines.push(`running ${j.kind}, ${j.mtok.toFixed(2)} Mtok`);
    if (stopped)
        lines.push(`${stopped} stopped, to resume`);
    if (error)
        lines.push(error);
    if (MODES.includes(mode))
        lines.push(pause ? 'click: resume' : 'click: pause starting; right click: also stop running jobs');
    return lines.join('\n');
}

export default class SpenderDotExtension extends Extension {
    enable() {
        this._dot = new Dot();
        Main.panel.addToStatusArea(this.uuid, this._dot, 0, 'right');
    }

    disable() {
        this._dot.destroy();
        this._dot = null;
    }
}

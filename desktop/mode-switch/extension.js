// The mode switch: the laptop's four modes in the top bar, the current one
// filled (what /run/laptop-mode holds), and a click on another runs
// `mode <name>`. `mode --help` has the modes and the file.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';

// MODE_ROOT moves the file as it moves bin/mode's (tests/mode-switch.test).
const STATE_FILE = `${GLib.getenv('MODE_ROOT') ?? ''}/run/laptop-mode`;
const MODE = GLib.build_filenamev([GLib.get_home_dir(), 'bin', 'mode']);
const ICONS = {
    silent: 'weather-clear-night-symbolic',
    quiet: 'weather-windy-symbolic',
    balanced: 'power-profile-balanced-symbolic',
    performance: 'power-profile-performance-symbolic',
};
// The house style's tooltip delays.
const HOVER_MS = 750;
const FOCUS_MS = 500;

const Switch = GObject.registerClass(
class Switch extends PanelMenu.Button {
    _init() {
        super._init(0.5, 'Mode', true);
        // The buttons inside answer the pointer; the panel button around them
        // would light up as one piece.
        this.reactive = false;
        this.track_hover = false;
        this.can_focus = false;

        const box = new St.BoxLayout({style_class: 'mode-switch', y_align: Clutter.ActorAlign.CENTER});
        this.add_child(box);
        this._buttons = {};
        for (const [name, icon] of Object.entries(ICONS)) {
            const button = new St.Button({
                style_class: 'mode-switch-button',
                child: new St.Icon({icon_name: icon, style_class: 'mode-switch-icon'}),
                can_focus: true,
                accessible_name: name,
            });
            button.connect('clicked', () => this._choose(name));
            button.connect('notify::hover', () => this._hint(button, button.hover, HOVER_MS));
            button.connect('key-focus-in', () => this._hint(button, true, FOCUS_MS));
            button.connect('key-focus-out', () => this._hint(button, false));
            box.add_child(button);
            this._buttons[name] = button;
        }

        this._label = new St.Label({style_class: 'dash-label mode-switch-label'});
        this._label.hide();
        Main.layoutManager.addChrome(this._label);
        this._hinted = null;
        this._hintTimer = 0;

        this._limits = {};
        this._cancellable = new Gio.Cancellable();
        this._readLimits();

        this._current = null;
        this._pending = null;
        this._next = null;
        this._file = Gio.File.new_for_path(STATE_FILE);
        this._monitor = this._file.monitor_file(Gio.FileMonitorFlags.NONE, null);
        // bin/mode truncates the file before it writes the name, so a read on
        // the first change finds it empty; the write is complete at its close.
        this._monitor.connect('changed', (_m, _f, _o, event) => {
            if (event === Gio.FileMonitorEvent.CHANGES_DONE_HINT || event === Gio.FileMonitorEvent.DELETED)
                this._read();
        });
        this._read();
    }

    _read() {
        this._file.load_contents_async(this._cancellable, (file, result) => {
            let name = null;
            try {
                const [, bytes] = file.load_contents_finish(result);
                name = new TextDecoder().decode(bytes).trim();
            } catch (e) {
                if (e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                    return;
            }
            this._current = name in ICONS ? name : null;
            this._draw();
        });
    }

    _readLimits() {
        run([MODE, 'list', '--json'], this._cancellable, (ok, output) => {
            if (!ok) {
                this._limitsError = output.trim().split('\n').pop() || 'mode list --json failed';
                return;
            }
            try {
                for (const mode of JSON.parse(output))
                    this._limits[mode.name] = mode;
            } catch (e) {
                this._limitsError = `mode list --json: ${e.message}`;
            }
            this._showHint();
        });
    }

    // The mode a click asked for shows at once; the file takes over once the
    // run ends. A click during a run waits for it, and the last one wins.
    _choose(name) {
        if (this._pending) {
            this._next = name;
        } else if (name !== this._current) {
            this._pending = name;
            run([MODE, name], this._cancellable, (ok, output) => this._ran(name, ok, output));
        }
        this._draw();
    }

    _ran(name, ok, output) {
        if (ok)
            this._current = name;
        else
            Main.notify('Mode', reason(output) || `mode ${name} failed`);
        this._pending = null;
        const next = this._next;
        this._next = null;
        this._read();
        if (next && next !== name)
            this._choose(next);
    }

    _draw() {
        const shown = this._next ?? this._pending ?? this._current;
        for (const [name, button] of Object.entries(this._buttons)) {
            button.checked = name === shown;
            pulse(button, name === shown && this._pending !== null);
        }
        this._showHint();
    }

    _hint(button, on, delay) {
        if (this._hintTimer) {
            GLib.source_remove(this._hintTimer);
            this._hintTimer = 0;
        }
        if (!on) {
            if (this._hinted === button) {
                this._hinted = null;
                this._showHint();
            }
            return;
        }
        if (this._hinted) {
            // Moving along the switch keeps the tooltip up.
            this._hinted = button;
            this._showHint();
            return;
        }
        this._hintTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, delay, () => {
            this._hintTimer = 0;
            this._hinted = button;
            this._showHint();
            return GLib.SOURCE_REMOVE;
        });
    }

    _showHint() {
        const name = Object.keys(this._buttons).find(n => this._buttons[n] === this._hinted);
        if (!name) {
            this._label.hide();
            return;
        }
        this._label.clutter_text.set_markup(this._describe(name));
        this._label.show();
        const [x, y] = this._hinted.get_transformed_position();
        const [width, height] = this._hinted.get_transformed_size();
        const labelX = Math.floor(x + (width - this._label.width) / 2);
        this._label.set_position(
            Math.clamp(labelX, 0, global.stage.width - this._label.width),
            Math.floor(y + height + 6));
    }

    _describe(name) {
        const lines = [`<b>${name}</b>${state(name, this._current, this._pending, this._next)}`];
        const mode = this._limits[name];
        if (mode)
            lines.push(mode.for, ...limits(mode));
        else if (this._limitsError)
            lines.push(this._limitsError);
        if (!this._current && !this._pending)
            lines.push('', 'no mode applied since boot (mode install, then a mode)');
        return lines.map((line, i) => i ? GLib.markup_escape_text(line, -1) : line).join('\n');
    }

    _onDestroy() {
        this._cancellable.cancel();
        this._monitor.cancel();
        if (this._hintTimer)
            GLib.source_remove(this._hintTimer);
        this._label.destroy();
        super._onDestroy();
    }
});

// The line that says why a run failed: the last one, but for what pkexec adds
// after a refusal.
function reason(output) {
    return output.split('\n').filter(line => line && line !== 'This incident has been reported.').pop();
}

function state(name, current, pending, next) {
    if (name === next)
        return ', next';
    if (name === pending)
        return ', switching…';
    if (name === current)
        return ', current';
    return '';
}

function limits({fan_rpm, ac_watts, battery_watts}) {
    const watts = w => {
        const [sustained, burst] = w.split('/');
        return sustained === burst ? `${sustained} W` : `${sustained} W sustained, ${burst} W bursts`;
    };
    return [
        `fans at most about ${fan_rpm.toLocaleString('en')} rpm`,
        `CPU on AC: ${watts(ac_watts)}`,
        `CPU on battery: ${battery_watts ? watts(battery_watts) : "the firmware's limits"}`,
    ];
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

// Calls back with whether argv succeeded and what it printed, both streams
// merged; never on a cancelled run.
function run(argv, cancellable, done) {
    let proc;
    try {
        proc = Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE);
    } catch (e) {
        done(false, `${argv.join(' ')}: ${e.message}`);
        return;
    }
    proc.communicate_utf8_async(null, cancellable, (p, result) => {
        try {
            const [, output] = p.communicate_utf8_finish(result);
            done(p.get_successful(), output ?? '');
        } catch (e) {
            if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                done(false, e.message);
        }
    });
}

export default class ModeSwitchExtension extends Extension {
    enable() {
        this._switch = new Switch();
        Main.panel.addToStatusArea(this.uuid, this._switch, 0, 'right');
    }

    disable() {
        this._switch.destroy();
        this._switch = null;
    }
}

"""What a tool call does, told from its name and its command line.

A command line counts as the heaviest act among its parts: one that reads two files and runs the suite spent its time on
the suite. A job counts as the command it was started with, and a script as what is in it, where the transcript wrote
either; else its name tells.
"""

import re
from collections.abc import Iterator

ACTS = ("user", "review", "agents", "test", "sleep", "build", "run", "land", "write", "read")
"""Every act, the heaviest first."""

BY_TOOL = {
    **dict.fromkeys(("Read", "Grep", "Glob", "WebSearch", "WebFetch", "ToolSearch", "Skill", "LSP"), "read"),
    **dict.fromkeys(("Write", "Edit", "NotebookEdit", "MultiEdit"), "write"),
    **dict.fromkeys(("Agent", "Task", "Workflow"), "agents"),
    **dict.fromkeys(("TaskOutput", "Monitor", "ScheduleWakeup"), "sleep"),
    **dict.fromkeys(("AskUserQuestion", "ExitPlanMode"), "user"),
}
SHELLS = ("Bash", "PowerShell")

# What a simple command does, the first that matches; one none matches runs a program.
COMMANDS = [(act, re.compile(rule)) for act, rule in (
    ("agents", r"(dispatch (.* )?(wait|spawn-wait)|spawn\b|model-runs run|session-message|claude\b|agy\b|codex\b)"),
    ("review", r"(\S*/)?(review|review\.sh)\b(?!.*--help)"),
    ("test", r"\S*(mutants?|mutate|stryker|leaktest)\S*\b"),
    ("test", r"(\S*/)?(pytest|py\.test|vitest|jest|ruff|mypy|pyright|ty|tsc|eslint|shellcheck|biome|oxlint|mutmut|hypothesis"
             r"|coverage|render-lint|playwright test|run_stage|contained_run\S*)\b"),
    ("test", r"(make|just|npm|pnpm|bun|yarn|cargo|go|nix|deno|node)\b.*"
             r"\b(test\S*|check\S*|lint\S*|cov\S*|typecheck\S*|clippy|mutat\S*|fuzz\S*)\b"),
    ("test", r"\S*(\.test|\.test\.\w+|_test\.\w+|/test_\w+\.py|tests/\S+|mutat\S*\.(py|sh)|fuzz\S*)([\s)]|$)"),
    ("test", r"(bash|sh|python3?|node|bun)\s+(-\S+\s+)*\S*(\.test|test\S*\.(py|sh|ts|js)|tests/\S+|mutat\S*)([\s)]|$)"),
    ("build", r"(npm (ci|i|install)|pnpm (i|install)|uv (sync|lock|pip|venv)|pip|nix (build|develop|flake)|nixos-rebuild|docker"
              r"|podman|cargo build|make (install|build|setup)\S*|home-manager|apt|bun install)\b"),
    ("sleep", r"(sleep|wait|until|while|inotifywait|tail\b.*(?:\s-f\b|--pid)|gh run watch)\b"),
    ("land", r"\S*/dispatch\b|(git (add|commit|merge|push|pull|fetch|rebase|checkout|switch|worktree|stash|restore|reset|rm|mv"
             r"|cherry-pick|tag|clean|apply|archive|clone|revert|branch|init|config)|dispatch|mq|merge-queue|tracker"
             r"|make release\S*|gh)\b|git -C \S+ (add|commit|merge|push|pull|fetch|rebase|checkout|worktree|rm|mv|tag|restore|reset)\b"),
    ("write", r"(sed -i|tee|cp|mv|mkdir|rm|touch|ln|chmod|install|patch|truncate|perl -\S*i)\b|sed .*\s-i\b|cat\s*>|cat <<.*>"),
    ("read", r"(cat|sed|head|tail|less|ls|find|rg|grep|egrep|zgrep|awk|cut|sort|uniq|wc|tr|jq|yq|tree|stat|file|diff|cmp|column|git"
             r"|echo|printf|test|\[|\[\[|true|false|pwd|which|command|type|date|env|printenv|hostname|uname|nproc|uptime|ps|pgrep"
             r"|pstree|df|du|free|lscpu|basename|dirname|realpath|readlink|curl|wget|man|job (log|probe|stop|rm|--help)|job$|export"
             r"|set|source|\.|exit|read|local|shift|if|then|else|fi|for|do|done|case|esac|kill|pkill|xargs|seq|unset|trap|ast-grep"
             r"|sha256sum|md5sum|systemctl|journalctl|session-page|board|transcripts|\w+ --help)([\s)]|$)"),
)]
TESTS_WITHIN = re.compile(r"\b(make\s+(-\S+\s+)*\S*(test|check|cov)|pytest|vitest)|\.test\b|/test_\w+\.py|leaktest|mutat")
"""A test somewhere in a script, or in the arguments of a program nothing above knows."""

# What a job is, where the transcript did not start it, by the words agents name jobs with.
JOB_NAMES = [("test", re.compile(r"test|suite|full|check|cov|fast|mut|lint")), ("review", re.compile(r"review|\brev")),
             ("agents", re.compile(r"dispatch|spawn|worker|agent"))]

# What stands before the command it runs: a function's opening, an assignment, a keyword, `timeout 60`, `nix develop -c`,
# `uv run --with x`, `ssh host`, a variable that takes the command's output.
SSH = r"ssh\s+(?:-[bcDEeFIiJLlmOopQRSWw]\s+\S+\s+|-\S+\s+)*+[\w@.-]+\s+"
BEFORE = re.compile(
    r"^(?:[\w-]+\s*\(\)\s*\{\s*"
    r"|\w+=(?>'[^']*'|\"[^\"]*\"|\$\([^)]*\)|(?!\$\()[^\s'\"])*+\s+"
    r"|\w+=\$\((?![(<])\s*"
    r"|(?:then|do|else|if|!|time|nohup|exec|sudo|env|command|nice(?: -n \S+)?|setsid|xvfb-run(?: -a)?|nosleep(?: --)?|systemd-inhibit)\s+"
    r"|timeout\s+(?:-\S+\s+)*+\S+\s+|\(\s*|\{\s*"
    r"|(?:nix develop|nix shell)\b.*?(?:-c|--command)\s+"
    r"|(?:uv run|uvx|npx|bunx|pnpm exec|poetry run)\s+(?:--?(?:with|python|project|extra|group|from|with-requirements|directory)"
    r"(?:=|\s+)(?:'[^']*'|\"[^\"]*\"|\S+)\s+|-\S+\s+)*+(?:run\s+)?"
    r"|" + SSH + r"(?!['\"]))")
NOTHING = re.compile(r"[#)}]|(cd|pushd|popd|\w+=\S*$|done|fi|esac)\b|\w+=(?!\"\$\([^(<]).*$")
PIECE = re.compile(r"""\\.|'[^']*'|"(?:\\.|[^"\\])*"|(?P<cut>\n|;|&&|\|\|?|(?<![>&])&(?![>&]))|.""", re.DOTALL)
HEREDOC = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?([^\n]*)\n.*?^\s*\1$", re.DOTALL | re.MULTILINE)
WRITTEN = re.compile(r"(?:cat|tee)\s*>?\s*(\S+)\s*<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n(.*?)^\s*\2$", re.DOTALL | re.MULTILINE)
WITHIN = re.compile(r"(?:(?:env (?:-u \S+ )*)?(?:ba|z)?sh\s+-\w*c\s+|" + SSH + r")(?P<quote>['\"])(?P<line>.*)(?P=quote)"
                    r"|\w+=\"\$\((?P<value>.*)\)\"", re.DOTALL)
"""A command line inside another: a shell's, the one ssh hands to a host, or the one a variable takes its value from."""
JOB = re.compile(r"job (run|call|wait)\b(.*)", re.DOTALL)
STARTS = re.compile(r"(?:.*\s)?job (?:run|call)\s+(.*?)\s--\s(.*)", re.DOTALL)
DEEPEST = 3
LONGEST = 20_000
"""Characters of a script that are looked at."""


class Known:
    """What a transcript's calls told of the jobs they started and the scripts they wrote, each by its name."""

    def __init__(self) -> None:
        self.jobs: dict[str, str] = {}
        self.scripts: dict[str, str] = {}

    def learn(self, tool: str, given: dict) -> None:
        if tool == "Write":
            self.scripts[base_name(str(given.get("file_path") or ""))] = str(given.get("content") or "")[:LONGEST]
        command = str(given.get("command") or "") if tool in SHELLS else ""
        if "<<" in command:
            self.scripts |= {base_name(m[1]): m[3][:LONGEST] for m in WRITTEN.finditer(command)}
        if "job " in command:
            for part in simple_commands(command):
                if (m := STARTS.match(part)) and (name := job_named(re.sub(r"--(?:cwd|within|as)\s+\S+", "", m[1]))):
                    self.jobs[name] = m[2]


def act_of(tool: str, given: dict, known: Known) -> str:
    """The act of one call: one of ACTS."""
    return heaviest(str(given.get("command") or ""), known) if tool in SHELLS else BY_TOOL.get(tool, "run")


def heaviest(command: str, known: Known, depth: int = 0) -> str:
    text = HEREDOC.sub(r" <<HEREDOC\2\n", command.replace("\\\n", " "))
    return min((act_of_simple(part, known, depth) for part in map(bare, simple_commands(text)) if part and not NOTHING.match(part)),
               key=ACTS.index, default="read")


def act_of_simple(part: str, known: Known, depth: int) -> str:
    if (inner := WITHIN.match(part)) and depth < DEEPEST:
        return heaviest(inner["line"] or inner["value"] or "", known, depth + 1)
    if job := JOB.match(part):
        started = re.split(r"\s--\s", part, maxsplit=1)
        if job[1] == "wait":
            return act_of_job(job_named(job[2]), known, depth)
        return heaviest(started[1], known, depth + 1) if job[1] == "call" and len(started) > 1 and depth < DEEPEST else "read"
    act = next((act for act, rule in COMMANDS if rule.match(part)), "run")
    if act == "run":
        script = next((known.scripts[name] for word in part.split()[:4] if (name := base_name(word)) in known.scripts), "")
        if TESTS_WITHIN.search(part) or TESTS_WITHIN.search(script):
            return "test"
    return act


def act_of_job(name: str, known: Known, depth: int) -> str:
    if name not in known.jobs or depth >= DEEPEST:
        return next((act for act, said in JOB_NAMES if said.search(name)), "sleep")
    act = heaviest(known.jobs[name], known, depth + 1)
    if act in ("read", "write"):  # nobody waits on those: the job ran a program they stood beside
        return "run"
    return "test" if act == "run" and re.search(r"test|suite|mut", name) else act


def job_named(words: str) -> str:
    return next((w.strip("\"'") for w in words.split() if not w.startswith("-") and not w.isdigit()), "")


def bare(part: str) -> str:
    while (m := BEFORE.match(part)) and m.end():
        part = part[m.end():].strip()
    return part


def simple_commands(text: str) -> Iterator[str]:
    """The commands of a line, cut at the operators outside quotes."""
    held = ""
    for m in PIECE.finditer(text):
        if m["cut"]:
            yield held.strip()
            held = ""
        else:
            held += m[0]
    yield held.strip()


def base_name(word: str) -> str:
    return word.strip("\"'").rsplit("/", 1)[-1]

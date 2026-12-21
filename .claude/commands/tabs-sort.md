---
description: Sort max's open Firefox tabs in one round, closing, grouping and saving them on his word given on one page. Use when max, or Jarvis through him, asks to sort, clean up or triage his tabs.
---

`firefox-tabs` (`bin/`) does the work, and `firefox-tabs --help` and `firefox-tabs review --help` say what each command does and the schema of each file.
You propose; max rules on the whole set on one page; only what he left in is applied.
Nothing here acts on a tab before he applies the set, except writing a link down (step 3).

1. **Read the tabs**: `firefox-tabs list --json`.
   Every id null means Firefox is not running: stop and say so, since nothing can be applied.
2. **Read what max is about.**
   Jarvis keeps his goals, projects and plans in its vault, cloned at `~/repos/github/MaxWolf-01-clanker/jarvis-vault` (read it, never commit there): its `always-read.md` first, then the notes the tabs touch.
   A tab on what he is working on now stays open or joins a group named for that work; one on something he dropped is a close.
3. **Propose an action for each tab worth one**:
   - `close`: a duplicate (two tabs on one URL are two ids: close all but one), a search, a page done with, a login or error page.
     Where the page holds something he still has to do, write its link into the todo file it belongs to before proposing, and name the file in the reason.
   - `group` under a `name`: tabs of one piece of work.
   - `save` to a to-read list (`to`): an article, paper or video he means to read and is not reading now.
     The list is `~/Documents/to-read.md` unless he names another.
   - `keep`: only where he might expect another action, saying why not.
   Pinned tabs and the selected tab in each window stay as they are, with no proposal.
   Each proposal's `reason` says, in 80 to 300 characters, what the tab is and why this action, so he never has to open it to decide.
4. **Write the proposals** as one JSON file in a directory of your own (`mktemp -d`), each with the tab's `url` exactly as `list` gave it.
   `firefox-tabs review` refuses a malformed set whole and names every fault: fix them and run it again.
5. **Put them to max**: `firefox-tabs review <file> --json`, run as a job (`/mx:tmux`), since it waits until he applies the set.
   The page opens by itself; tell him it is open.
   Wait on the job, with no deadline shorter than his day.
6. **Report** what was not applied as proposed, from its output: a `gone` or `changed` tab moved on after you read it, and a `failed` one says why.
   Then push the sorted tabs to Jarvis: `jarvis-sync --tabs`.

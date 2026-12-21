# Branchly

A calm Git client for Linux and Windows: your projects in collapsible categories,
a clear picture of what changed, and merges you can actually understand.

Built because GitHub Desktop has no official Linux build, and because managing a
dozen projects needs categories, favourites and a single glance at "where is
something new", locally *and* on the server.

![Main window](docs/screenshots/main-window-dark.png)

## What it does

**Projects, organised**
- One search fills the list: point it at a folder and it finds every git project
  below, everything new pre-ticked, ready to add in one click. It offers this by
  itself on the first start, and never brings it up again
- Free-form categories you can collapse and expand; the state is remembered
- A star per project pins it to the top of its category
- Sorting: A - Z, Z - A, newest change first, recently opened first, projects with
  changes first, or your own order
- A block on top lists every project with changes, from A to Z
- Folders are checked in the background and whenever the window comes to the front
- Optional automatic fast-forward when the server has news
- `branchly-cli` lets AI tools suggest commit titles and, if allowed, commit and push
- Search across every project, including inside collapsed categories
- Badges per project: local changes, unpushed commits, news on the server,
  conflicts waiting for a decision

**Knowing what is new**
- It refreshes when you come back to it. Edit files in your editor, click back
  onto Branchly, and what you see is what is on disk. Switching project refreshes
  that one too. Both are rate limited, so alt-tabbing does not mean a round of
  `git status` per keystroke
- A background check on a configurable interval (off, 5, 10, 15, 30, 60, 120 minutes; 10 by default)
- Manual check for one project or for all of them, with progress
- The online check uses `git ls-remote`, which asks the server a question and
  changes nothing locally, so a background check can never move your refs

**Seeing what changed**
- Side-by-side or single-column, with word-level highlighting inside changed lines
- Side-by-side is two views, not one wide table: both stay visible however narrow
  the panel gets, each has its own horizontal scrollbar, and either one scrolls
  both, because comparing two unrelated places is not comparing
- Whitespace-only changes can be hidden
- Comparison targets: your edits vs. staged, staged vs. last commit, your edits
  vs. last commit, one commit vs. another, one branch vs. another
- Every file gets compared, not only the ones made of lines. Images are shown
  before and after; anything else gets its size and the date it was written on
  both sides, plus a sentence saying what changed. A side that does not exist says
  so, and a date that cannot be established is a dash rather than a guess
- Each row in the list carries its marker the way GitHub Desktop does it: `+` for
  a file that was not there before, `•` for one that was replaced, `−` for a
  deletion, `→` for a move, `!` for a conflict

![Comparing a file with no readable diff](docs/screenshots/binary-comparison-dark.png)
- Any file opens in your default program, or in its folder

**Everyday Git without the vocabulary**
- Tick the files that belong together, write a summary, save. New changes are
  ticked; whatever you untick stays unticked after a restart, and is forgotten
  once it has been committed
- Saving, uploading and fetching run in the background: the window keeps
  answering, an hourglass shows on the button, in the status bar and in the
  project's row, and another project can be used meanwhile
- Right-click a file to ignore it, everything with its extension, or its whole
  folder. The entry is anchored and escaped, so it matches that file and not a
  file that happens to share its name
- Branch: create, switch, rename, delete
- Fetch, pull and push with the counts on the buttons
- One action brings *every* project up to the server's version. Fast-forward only:
  nothing is merged, nothing is overwritten, and every project that was skipped is
  named with the reason: unsaved work, own commits, a waiting conflict
- Graph view with lanes: check out a version, branch from it, merge it,
  cherry-pick, revert, move the branch, tag it, or compare two versions
- Double-click a version to list its files. Tick some, then download them as they
  were into a folder of your choice, or put that state back into the project after
  a question that names every file whose uncommitted work would be lost

**Merge conflicts, one decision at a time**

![Conflict assistant](docs/screenshots/conflict-assistant-dark.png)

Three columns (your change, the server's, the result) with the reason in plain
words and four buttons. No `<<<<<<<` markers, no "ours" and "theirs", no SHAs.
Nothing is written until every decision is made, and backing out restores exactly
the state from before.

**GitHub, read and write**
- Pull requests: open them, edit them, comment, review (approve, request changes,
  comment), merge with the method of your choice, close, reopen, release a draft.
  A merge sends the commit it believes it is merging, so a push in the meantime
  cancels it instead of merging something you never saw
- Issues: the full list in every state, create, edit, labels, assignees,
  milestones, comments, close as done or as not planned, reopen
- Releases: publish, edit, delete, attach and remove files, and let GitHub write
  the changelog. Deleting a release leaves its tag alone, because a tag someone
  already fetched does not come back by being recreated
- Actions: see the runs and their jobs, start one again, repeat only the failed
  jobs, cancel one that is going, remove an old one
- Repository settings: description, website, topics, default branch, visibility,
  the switches for issues, wiki and boards, archiving. Only what you changed is
  sent
- Create a repository on GitHub and clone it in the same step. Private by default:
  a repository made public by mistake cannot be made unseen
- Delete a repository, behind the only confirmation in this program that asks you
  to type the name, because it is the only action that cannot be undone
- Build status as traffic lights, author avatars, and non-GitHub remotes say so
  plainly instead of showing empty panels
- A repository renamed or moved on GitHub is noticed when the project is opened,
  and the remote follows it the way GitHub Desktop does: same transport, new name,
  the folder on disk left alone
- Labels, milestones and collaborators are managed here too, and a review can
  be requested from anyone who can be assigned
- An action the token may not perform is disabled with the reason, not hidden

![GitHub panel](docs/screenshots/github-panel-dark.png)

**It explains itself**
- Hover anything and it says what it does, what it does not do, and what to watch
  out for. A disabled button says why it is disabled
- The explanations are translated like everything else, and a test catches both a
  control that was given none and a key that was written twice

**Two languages, two themes**
- German and English; a new language is one JSON file in `locales/`
- Dark and light, switched from the menu bar under View, Appearance, and
  applied the moment it is picked. A new theme is one entry in `config/theme.py`
- A control that cannot do anything right now looks like it: every widget kind
  has a muted disabled state, accent-coloured buttons included
- The window goes down to about 930 pixels wide with every control still
  reachable, so it keeps its maximise button on any screen
- Sending and fetching work on a machine where Git has no stored login: for a
  GitHub HTTPS remote, Branchly offers the token from its keychain, through
  `GIT_ASKPASS` so it never reaches a file or a command line
- Sign in from the Account menu, either through the browser with GitHub's device
  flow or by pasting a token. Either way the token is checked before it is kept
  and lives in the system keychain
- Side by side, with a drop-down for how much unchanged text to show around a
  change: 3 to 50 lines, or the whole file. Showing the whole file puts a bar
  between the two columns that maps every change in it, so a click goes straight
  to the next one instead of scrolling for it
- A tick above every block of a diff, so two unrelated edits in one file do not
  have to go into the same commit. What you leave out stays on disk
- Branch rename and delete, stash, tags, the server address, and an overwrite
  that uses `--force-with-lease` so it fails rather than deleting somebody's work
- The installer adds Branchly to the application menu
- Revert a whole project or any selection of files, always through a window that
  names every file and what happens to it. Files Git never had a copy of are
  listed apart, in bold, because deleting those is the half nothing can undo
- Adding a folder that is not a project yet offers to make it one, then asks for
  the server address
- Right-click a local-only project to give it a server. Branchly proposes the
  address from the company your other projects keep, asks the server what is
  already there, and spells out the choice when both sides have their own history

**Keeping itself up to date**
- Once a day on startup Branchly asks GitHub whether a newer version exists and
  says so in a strip you can dismiss; Help → “Check for updates…” asks right away
- “Not now” means *now*: the find is remembered, so the strip is back on the next
  start without asking GitHub again, and gone once you installed it
- Every change since your version is listed, not just the newest commit
- An unpushed commit of your own is not an update: `ahead_by` from the compare
  endpoint decides, with `git merge-base` as the fallback
- One button fetches it and restarts. Your projects, settings and token stay as
  they are, and uncommitted changes in Branchly's own folder block the update
  instead of being thrown away
- The startup check can be switched off in Settings → Automatic checks

## Install

Needs Python 3.11+ and Git.

```bash
cd ~/Applications/branchly
./install_dependencies.py      # opens a window: creates .venv, installs the
                               # pinned package versions, offers Qt system libs
./branchly.sh
```

On Windows: `python install_dependencies.py`, then `branchly.bat`.

Use `./install_dependencies.py --cli` for a terminal-only install (scripts, SSH).
You can run the installer again anytime to repair missing or wrong-version
packages; Settings → General also has “Repair dependencies…”.

`python3 run.py` works too: it notices that the dependencies live in `.venv` and
hands itself over to that interpreter. If something is missing, it opens the
installer window instead of printing a traceback.

For a desktop entry on Linux:

```bash
cp resources/branchly.desktop ~/.local/share/applications/
```

## Single-file executable (no Python needed)

Branchly can also be built as one executable file that carries Python, Qt and
every package it needs. One script does the whole build:

```bash
./build-exe.py          # Linux   -> dist/branchly-linux-x86_64-<version>-build<build>
py build-exe.py         # Windows -> dist/branchly-windows-x86_64-<version>-build<build>.exe
```

The file name carries the version, for example `branchly-linux-x86_64-0.10.2-build31`.

- **Build on the system the file is for.** PyInstaller cannot build for another
  system: the Linux file runs on Linux only, the `.exe` on Windows only. Both
  come from the same code.
- **Build from a checkout with its full history.** The version is derived from
  the commits, so the script writes `VERSION` first and the file carries it.
- **Linux: the file runs on systems with the same or a newer glibc as the build
  machine.** Build on the oldest system you want to support; the release
  workflow uses Ubuntu 22.04.
- `--clean` rebuilds the build environment in `build/exe/`, `--keep-env` reuses
  it without updating.

What stays outside the file, on purpose:

| Component | Where it comes from |
|---|---|
| Git | the system's `git`, exactly as for a checkout. Branchly refuses to start without it |
| Graphics libraries (Linux) | the system's X11/Wayland and OpenGL libraries, the ones `install_dependencies.py` offers for a checkout (`libxcb-cursor0`, `libxkbcommon-x11-0`, `libegl1`, `libgl1`) |
| Keychain | the system's Secret Service (Linux) or Credential Manager (Windows), as before |

The executable has nothing to install, so Settings → General shows *Repair
dependencies* greyed out with a note saying so. On its first start under Linux it
adds itself to the application menu, as the installer does for a checkout.

Every push to `main` runs `.github/workflows/release-exe.yml`. It builds both
files on GitHub (Ubuntu 22.04 and Windows) and publishes them as the release
`v<version>-build<build>`. The executable updates itself from these releases:
the newer file is saved next to the running one under its own name, the new
program then removes the old file and points the menu entry at itself. A
checkout keeps updating through git as before. The Linux file has to be made
executable once after downloading (`chmod +x`). Windows SmartScreen warns about
the unsigned `.exe`.

## Version number

Nobody types it. It is derived from the commit history, the same way as in the
other projects: `major.minor.patch (build)`, where minor counts the commits that
gave Branchly a new window (a new `ui/*_dialog.py`), patch the commits since, and
build every commit. See `version.py`.

The number lands in an untracked `VERSION` file, written after every commit by
`.githooks/post-commit`. The installer turns that hook on for a checkout; by hand
it is `git config core.hooksPath .githooks`.

## Security

Branchly runs the real `git` binary rather than reimplementing it, which is also
where most of its safety comes from. On top of that:

- **One credential, in the system keychain.** The GitHub token goes into the
  keychain (libsecret on Linux, Credential Manager on Windows), never into a
  config file. Without a keychain, the GitHub features stay off. Git operations
  use your own Git credential helper first; only when that has nothing for a
  GitHub HTTPS remote does Branchly offer the same token, through `GIT_ASKPASS`,
  so it reaches the one git process and never a file or a command line. No other
  host is ever offered it.
- **Writing to GitHub is never implicit.** Nothing is created, changed or deleted
  without a click that says so, and every list is read-only until the token says
  the account may write. Deleting a repository asks for its full name, typed out.
- **No shell, ever.** Every Git call is an argument list with `shell=False`, so a
  branch named `feature/x; rm -rf ~` is just a branch name.
- **Remote URLs are validated before Git sees them.** Carriage returns and
  newlines are refused (the shape behind CVE-2025-23040, where a crafted URL
  leaked credentials to another host), as are `ext::` URLs, `--upload-pack=` and
  anything starting with a dash.
- **Ref names are validated** against `git check-ref-format` rules plus a ban on
  leading dashes, so user input cannot turn into an option.
- **`GIT_TERMINAL_PROMPT=0`** so a missing credential fails immediately instead
  of hanging on a prompt nobody can see.
- **Cloning executes nothing.** Submodules are not initialised, and nothing in a
  freshly cloned repository is run.
- **Opening files refuses `.desktop` and similar descriptors**, which describe a
  command rather than hold content, and refuses any path outside the repository.
- **Destructive actions confirm first**, in a sentence saying what gets lost.
  Overwriting the server uses `--force-with-lease`, which fails if somebody
  pushed in the meantime; a plain `--force` push is not offered at all.
- **The bulk pull is fast-forward only.** Over twenty projects nobody is watching
  each one, so git is told to refuse anything but a fast-forward: it cannot build a
  merge commit, cannot leave a conflict behind, and cannot move a branch that has
  unsaved work in its tree. Skipped projects are fetched, which touches no file.
- **The update check is anonymous and never installs by itself.** It asks the
  public commits endpoint (the single-file executable: the releases endpoint)
  without your token, so it cannot spend your rate limit
  or leak the token to a redirect. Installing needs a click, refuses to run over
  uncommitted work, and the archive fallback never overwrites `.git`, `.venv`,
  `settings.json` or `repos.json`.

## Development

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/ruff check .
.venv/bin/python scripts/run_tests.py
QT_QPA_PLATFORM=offscreen .venv/bin/python scripts/generate_screenshots.py
```

The lint rules live in `ruff.toml` and are picked to match what the code already
does rather than to impose a new style. ruff is a development tool and is
deliberately not in `requirements.txt`: installing Branchly must not pull in a
linter.

The suite builds throwaway repositories with their own Git config, so it behaves
the same on a developer machine and on a bare CI runner.

## Documentation

- [`docs/MANUAL.en.md`](docs/MANUAL.en.md): how to use it, with a picture of
  every feature. The German one is [`docs/MANUAL.de.md`](docs/MANUAL.de.md);
  `scripts/build_manuals.py` rebuilds both and their screenshots
- [`docs/TECHNICAL.md`](docs/TECHNICAL.md): architecture and the reasoning behind it
- [`docs/UI_OVERVIEW.md`](docs/UI_OVERVIEW.md): what each panel is for

## Licence

MIT. See [`LICENSE`](LICENSE).

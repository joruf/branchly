# branchly

## Wissen aus Cursor-Chats

### Verhalten des Programms (Wünsche des Besitzers)
- Problemzustände (Divergenz, fehlende Anmeldung, fehlende Pakete) soll Branchly selbst erkennen und in der Oberfläche per Klick lösbar machen. Eine reine Fehlermeldung oder Terminalbefehle für den Benutzer reichen nicht.
- Gibt es mehrere sinnvolle Lösungen (z. B. Rebase oder Merge), bekommt jede einen eigenen Button, der Benutzer wählt.
- Typischer Ablauf des Besitzers: Ein Projekt beginnt ohne Git, das Repository kommt erst später dazu. Ein vorhandener Ordner mit Dateien muss sich deshalb direkt an Ort und Stelle übernehmen lassen (nach Rückfrage), die Dateien gehören dann zum Repository. Ein bereits vorhandenes anderes Git-Repository dort bleibt gesperrt.
- Lange Auswahllisten brauchen ein Suchfeld, das beim Tippen filtert. "Alle an-/abwählen" steht über der Liste, nicht darunter. In der GitHub-Suche ist anfangs nichts angehakt.

### Arbeitsweise
- Erst "fertig" melden, wenn der ganze Weg mit dem gemeldeten Fall geprüft ist, nicht nur die Unit-Tests. Teilkorrekturen, die am nächsten Schritt wieder scheitern, haben den Besitzer verärgert.
- Eine laufende Branchly-Instanz hat noch den alten Code: nach Änderungen auf den Neustart hinweisen.
- "github title" heißt: eine englische einzeilige Commit-Überschrift für alles noch nicht Committete liefern.

## Project binding
Follow docs/WORKFLOW.md for every task. Every subagent prompt starts with the matching block from section 7.
check:       python3 validate.py (lint fails on new ruff findings only, baseline in scripts/lint-baseline.json; format, types, coverage, audit, sast have no binding step, reasons in the script)
architecture: docs/TECHNICAL.md
version:     derived from the git history by version.py, VERSION is written by the post-commit hook
docs:        README.md, docs/MANUAL.de.md, docs/MANUAL.en.md, docs/TECHNICAL.md, docs/UI_OVERVIEW.md
index:       none
ui language: English and German via locales/en.json and locales/de.json; code and comments English
design:      config/theme.py (colour tokens), ui/widgets.py (components)
render:      scripts/generate_screenshots.py, offscreen (QT_QPA_PLATFORM=offscreen)
shared:      locales/*.json, ui/main_window.py, CLAUDE.md, docs/*
cut lines:   gitops/ and services/ (no Qt widgets), ui/
secrets:     GitHub token in the system keychain via github_api/token.py, never printed or logged
models:      defaults of the standard
local rules: a running Branchly keeps the old code, ask for a restart after changes; tests run with isolated XDG_CONFIG_HOME

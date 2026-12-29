# Branchly: Aufbau der Oberfläche

## Gesamtlayout

```
┌──────────────┬──────────────────────────────────────────────────────────────┐
│              │ pmtool  main        [Branch…] [Server prüfen] [Holen] [Senden]│
│  Projekte    ├──────────────────────────────────────────────────────────────┤
│              │ ⓘ Hinweisstreifen (nur wenn es etwas zu sagen gibt)          │
│  Hinzufügen  ├──────────────────────────┬───────────────────────────────────┤
│  Repository  │ Änderungen│Graph│PRs      │ Gegenüberstellung                │
│  ┌─────────┐ │                          │                                   │
│  │ Suche   │ │  ☑ config.py             │ ┌─ Vergleichen: … ─ Nebeneinander ┐│
│  └─────────┘ │  ☑ notes.md              │ │  1 port = 8080 │ 1 port = 3000  ││
│  Sortierung  │                          │ │  2 debug=True  │ 2 debug=False  ││
│              │                          │ └────────────────────────────────┘│
│ ▾ Arbeit (1) │                          │                                   │
│   ★ pmtool   ├──────────────────────────┤                                   │
│ ▾ Privat (2) │ Kurzfassung…             │                                   │
│   ☆ consentry│ Beschreibung…            │                                   │
│   ☆ snappix  │        [2 Dateien in main │ speichern]                        │
│              │                          │                                   │
│ Zusammenfas. │                          │                                   │
│ Alle prüfen  │                          │                                   │
└──────────────┴──────────────────────────┴───────────────────────────────────┘
```

## Projektliste (`ui/sidebar.py`)

| Element | Zweck |
|---|---|
| Hinzufügen / Repository | Projekt aufnehmen. Kurze Labels, volle Beschriftung im Tooltip |
| Suchfeld | Filtert Name und Pfad, auch in zugeklappten Kategorien |
| Sortierung | Fünf Ordnungen; Favoriten stehen immer oben |
| Projekte mit Änderungen zuerst | Zeigt über den Kategorien den Block „Mit Änderungen“, A bis Z; ausgeblendet, wenn leer. Die Projekte fehlen währenddessen in ihrer Kategorie, abschaltbar in den Einstellungen |
| Scrollposition | Ein Neuaufbau zeigt den oberen Teil und behält die Auswahl; eine Prüfung ohne neue Reihenfolge lässt die Liste stehen |
| Kategorie-Kopf | Name und Anzahl, auf- und zuklappbar, Zustand wird gespeichert |
| Projektzeile | Sternchen, Name, Badges. Fehlender Ordner wird rot mit `!` markiert |
| Tooltip der Zeile | `repo_tooltip()`: Name, Serveradresse, lokaler Pfad, Prüfzeitpunkt |
| Zusammenfassung | Ein Satz über alle Projekte |
| Alle Projekte prüfen | Während des Laufs Fortschrittsbalken statt Zusammenfassung |
| Alle Projekte aktualisieren | Öffnet den Massen-Pull. Während einer Prüfung gesperrt, beide würden um dieselben Index-Sperren streiten |

Der Tooltip ist Rich Text. Qt entscheidet selbst, ob ein String Markup ist, also
genügt eine kleine Tabelle und es braucht kein eigenes Popup-Widget. Die Tabelle
ist der Punkt: Beschriftung links, Wert rechts, untereinander statt in einer
Zeile aneinandergereiht. Name, Pfad und URL gehen durch `html.escape()`, denn ein
spitzes Klammerzeichen im Namen würde sonst den Rest verschlucken. Der Tooltip
hängt an der ganzen Zeile, nicht nur am Namen.

`Registry.add()` liest die Adresse von `origin` direkt aus der Konfigurationsdatei
statt auf den ersten Scan zu warten, sonst behauptete ein eben hinzugefügtes
Projekt kurzzeitig, es habe keinen Server.

## Kopfzeile

Projektname und aktueller Branch links; rechts die Aktionen. Auf „Holen" und
„Senden" steht die Anzahl, sobald etwas anliegt. Ohne Server sind die drei
Server-Buttons ausgegraut.

## Hinweisstreifen (`ui/widgets.py`, `InlineMessage`)

Erscheint nur, wenn es etwas zu sagen gibt, und immer mit Erklärung:

| Anlass | Farbe |
|---|---|
| Projekt hat keinen Server | Info |
| Kein Branch ausgewählt (Detached HEAD) | Warnung |
| Server hat den Push abgelehnt | Warnung |
| Ordner nicht mehr gefunden | Gefahr |
| Konflikte offen, mit Button „Los geht's" | Warnung |

Dies ist bewusst kein Modal: eine Erklärung soll stehen bleiben, während man
weiterarbeitet.

Darüber liegt ein **zweiter** Streifen derselben Bauart, nur für Branchly selbst:
„Eine neuere Version ist verfügbar" mit *Installieren und neu starten* und *Jetzt
nicht*. Ein eigener Streifen, weil die nächste Projektauswahl den unteren neu
schreibt. Eine Nachricht über das Programm darf dabei nicht verschwinden.

## Reiter Änderungen (`ui/changes_panel.py`)

Rechts an jeder Zeile steht das Statuszeichen (`+` neu, `•` ersetzt, `−` gelöscht,
`→` umbenannt, `!` Konflikt), gezeichnet von `StatusGlyphDelegate`. Ein Delegate
und kein Widget pro Zeile, weil die Zeilen eine Ankreuzbox tragen, die die
Ansicht selbst zeichnet: mit einem eigenen Widget müsste man die nachbauen.

Dateiliste mit Häkchen; die Farbe der Zeile sagt die Art (geändert, neu, gelöscht,
umbenannt, nicht erfasst, Konflikt). Konfliktdateien sind fett und **nicht**
anhakbar, sie können erst nach der Entscheidung gespeichert werden.

Unten die Commit-Box. Der Button ist deaktiviert, solange keine Datei angehakt oder
keine Kurzfassung geschrieben ist; der Tooltip sagt, was fehlt.

Über den Commit-Feldern erscheint bei einem Vorschlag von `branchly-cli` ein
schmaler Streifen mit *Verwerfen*.

## Reiter Graph (`ui/graph_view.py`)

Lanes in Spalte 0, gezeichnet von einem Delegate. Punkt = Commit, Ring = „hier
stehst du", Farbe je Lane aus den Theme-Tokens. Rechts Betreff mit Branch- und
Tag-Namen, Autor, Datum. Kontextmenü mit allen Aktionen; Destruktives fragt nach.

## Reiter GitHub (`ui/github_panel.py`)

Kopfzeile mit dem Repository-Namen, „Repository-Einstellungen…" und
„Aktualisieren". Darunter vier Unterreiter: *Pull Requests*, *Issues*, *Releases*,
*Actions*.

Alle vier haben denselben Aufbau (`ui/github_lists.py`, Klasse `RemoteTab`):
Filterzeile, Liste, Detailansicht, Aktionsleiste. Eine Listenzeile trägt je nach
Reiter eine Ampel, zwei Zeilen Text und einen Avatar. Die Detailansicht ist ein
`QTextBrowser`, der Markdown rendert, denn Beschreibungen, Versionshinweise und
Kommentare sind auf GitHub Markdown.

Was nicht in die Aktionsleiste passt, liegt hinter „Mehr…". Aktionen, die gerade
nicht gehen, sind abgeschaltet und nicht versteckt, und der Tooltip nennt den
Grund: fehlendes Schreibrecht, ein archiviertes Repository, ein Entwurf, der noch
nicht zusammengeführt werden kann, eine Merge-Methode, die das Repository
abgeschaltet hat.

Die Aktionsleiste benutzt `FlowLayout` aus `ui/widgets.py` und bricht um, statt
überzulaufen. Acht Knöpfe passen bei voller Fensterbreite in eine Zeile, in einem
schmal gezogenen Panel werden daraus zwei oder drei. Ein `QHBoxLayout` hätte die
letzten Knöpfe rechts abgeschnitten, wo sie weder sichtbar noch erreichbar sind.

Jeder Zustand wird ausgesprochen: kein Token, kein GitHub-Projekt, Rate-Limit,
oder wirklich nichts offen. Eine leere Liste ohne Erklärung ist das, was Programme
kaputt aussehen lässt.

Kein Aufruf läuft im UI-Thread. Alles geht durch `ApiRunner`
(`ui/github_worker.py`), der die Aufrufe der Reihe nach abarbeitet.

## GitHub-Dialoge (`ui/github_dialogs.py`)

Issue, Pull Request, Merge, Prüfung, Kommentar, Release, Repository-Einstellungen
und Repository anlegen. Alle mit derselben Hülle: Formular, Hinweisstreifen für
die Prüfung der Eingabe, OK/Abbrechen. Keiner davon ruft die API auf, sie sammeln
nur Eingaben. Das Senden und das Melden des Ergebnisses liegt beim Panel.

Der Löschdialog für ein Repository ist bewusst anders: kein Ja/Nein, sondern der
vollständige Name zum Eintippen, und der Knopf bleibt bis dahin gesperrt.

## Gegenüberstellung (`ui/diff_view.py`)

Kopfzeile: Vergleichsziel, Darstellung, Abstände ignorieren, Wörter hervorheben,
`+n −n`, „Datei öffnen", „Im Ordner zeigen".

Fünf Zustände: Platzhalter („Wähle eine Datei"), eine Spalte, zwei Spalten,
Hinweis (Fehler), und `BinaryComparisonView` für alles, was keine vergleichbaren
Zeilen hat.

`BinaryComparisonView` hat zwei Spalten, Vorher und Nachher, jede mit Überschrift,
Herkunft („Auf deiner Festplatte", „Stand HEAD", „Bereit zum Speichern"), Vorschau
und darunter Größe und Datum. Die Vorschau ist bei einem Bild das Bild, sonst ein
gestricheltes Feld mit dem Dateityp. Unter beiden Spalten steht ein Satz zur
Größenänderung. Eine Seite, die es nicht gibt, schreibt das in ihr Vorschaufeld,
statt leer zu bleiben.

Die beiden Darstellungen sind zwei verschiedene Widgets, nicht zwei Varianten
derselben HTML-Tabelle:

- **Eine Spalte** ist ein `QTextBrowser` mit einem Dokument.
- **Nebeneinander** ist `ComparisonPanes`: ein `QSplitter` mit zwei
  `QTextBrowser`, links der alte Stand, rechts der neue. Über jedem steht ein
  `QLabel` mit „Alte Version" bzw. „Neue Version". Die Beschriftung sitzt über
  der Ansicht statt im Dokument, sonst scrollte sie genau dann weg, wenn man sie
  braucht. Jede Seite hat ihren
  eigenen waagerechten Scrollbalken, beide sind in beide Richtungen gekoppelt.
  Senkrecht ebenso, damit die Zeilen auf gleicher Höhe bleiben; dort wird nur der
  rechte Balken gezeichnet, weil zwei identische nebeneinander nur die Frage
  aufwerfen, welcher davon welcher ist.

Beide Seiten rendern eine Zeile pro Gegenüberstellungspaar, Leerzeilen
eingeschlossen, sonst laufen die Hälften auseinander.

## Konflikt-Assistent (`ui/conflict_dialog.py`)

```
┌─ Entscheidung 2 von 5 ─── config/app_settings.py ──────┐
│ Ihr habt beide dieselbe Zeile geändert.                │
├─────────────────┬─────────────────┬────────────────────┤
│ DEINE Änderung  │ VOM SERVER      │ ERGEBNIS           │
│ port = 8080     │ port = 3000     │ port = 8080        │
├─────────────────┴─────────────────┴────────────────────┤
│ [ Meine nehmen ] [ Andere nehmen ] [ Beide ] [ Selbst ]│
│ [ Das für alle übrigen so machen ]                     │
│ ← Zurück   [Abbrechen]        noch 3 offen   Weiter →  │
└────────────────────────────────────────────────────────┘
```

Drei Seiten: Einleitung (was ist passiert), Entscheidung (je Konflikt),
Abschluss. Die Ergebnis-Spalte bekommt einen farbigen Rahmen, sobald gewählt ist.

## Einstellungen (`ui/settings_dialog.py`)

Fünf Reiter: Allgemein, Automatische Prüfung, Gegenüberstellung, GitHub,
KI-Zugriff. Das
Erscheinungsbild steht nicht mehr darunter, es liegt in der Menüleiste.
Bearbeitet wird eine Kopie, Abbrechen lässt wirklich alles, wie es war. Nur der
GitHub-Reiter hat sofortige Wirkung: ein gespeichertes Token wird augenblicklich
gegen die API geprüft.

## Alle Projekte aktualisieren (`ui/pull_all_dialog.py`)

```
┌─ Alle Projekte aktualisieren ──────────────────────────┐
│ ┌────────────────────────────────────────────────────┐ │
│ │ Fertig                                             │ │
│ │ 2 aktualisiert · 6 neue Commits · 2 übersprungen   │ │
│ └────────────────────────────────────────────────────┘ │
│ ┌────────────────────────────────────────────────────┐ │
│ │ snappix · eigene Änderungen … · 3 warten am Server │ │
│ │ byteback · 3 neue Commits                          │ │
│ │ consentry · 3 neue Commits                         │ │
│ │ nudge · eigene Commits sind noch nicht gesendet    │ │
│ └────────────────────────────────────────────────────┘ │
│                                            [Schließen] │
└────────────────────────────────────────────────────────┘
```

Zwei Zustände in einem Fenster: Fortschritt und Bericht. Der Lauf beginnt in
`showEvent`, sobald das Fenster steht. Die Aktion zu wählen war schon die
Entscheidung, ein *Start*-Knopf hat dieselbe Frage nur ein zweites Mal gestellt.
Zeilenfarbe nach Ausgang: `success` vorgespult oder gesendet, `text_muted` schon
aktuell, `warning` übersprungen, `danger` fehlgeschlagen. Modal, und während des
Laufs wartet *Schließen*: es wird in Arbeitsbäume geschrieben.

Dasselbe Fenster sendet auch alle Projekte (*Branch → Alle Änderungen zum Server
senden…*). `BulkMode` trägt die Arbeit (`puller.pull_one` oder `pusher.push_one`)
und jeden Textschlüssel ausgeschrieben (`pull_all.*` oder `push_all.*`), damit jeder sich dort finden lässt, wo er gebraucht wird. `autostart=False`
gibt es nur für Tests und Screenshots, die den Lauf selbst steuern.

## Updates (`ui/update_dialog.py`)

```
┌─ Updates ──────────────────────────────────────────────┐
│ Branchly                                               │
│ Version 0.1.0                                          │
│ ┌────────────────────────────────────────────────────┐ │
│ │ Eine neuere Version ist verfügbar                  │ │
│ │ Graph-Layout beschleunigt · Branchly kann sie holen│ │
│ └────────────────────────────────────────────────────┘ │
│ Installiert fa5cf9e424, verfügbar 9c1d7ab002.          │
│ [Erneut prüfen]   [Installieren und neu starten][Zu]   │
└────────────────────────────────────────────────────────┘
```

Über *Hilfe → Nach Updates suchen…* oder über den Streifen. Prüfen und Installieren
laufen auf einem Worker-Thread. Während des Installierens ist *Schließen* gesperrt:
ein Worker, der Dateien schreibt, darf nicht ins Leere laufen. Nichts wird ohne
Rückfrage installiert, und der Neustart passiert erst, wenn das Fenster weg ist.

## Wann sich das Fenster aktualisiert

Beim Fokuswechsel (`changeEvent`, Ordner aller Projekte) und beim Projektwechsel (`_activate`), zusätzlich
zum Intervall und zum Start. Beides ist gebremst: der Fokus über eine Drossel auf
zwei Sekunden, der Projektwechsel über einen 300-ms-Timer, der bei jedem weiteren
Wechsel neu anläuft.

## Weniger Knöpfe, mehr Menü

Die Kopfzeile eines Projekts trägt nur noch *Senden*. Neuer Branch, Branch
wechseln, Server prüfen und Holen stehen ausschließlich im Branch-Menü, *Alle
Projekte prüfen* und *aktualisieren* ausschließlich unter der Projektliste. Zwei
Orte für dieselbe Aktion sind zwei Orte, die korrekt bleiben müssen, und der
zweite gewinnt nichts.

Die Erklärungen sind mitgewandert: die Tooltips hängen jetzt an den
Menüeinträgen, und die Anzahl wartender Commits steht am Holen-Eintrag, den
`_refresh_branch_menu()` beim Öffnen beschriftet.

## Menü auf leerer Fläche (`ui/changes_panel.py`, `ui/gitignore_dialog.py`)

Ein Rechtsklick, der auf keine Datei trifft, meint das Projekt als Ganzes:
*.gitignore bearbeiten*, *Ordner öffnen*, *Aktualisieren*, *Alle Änderungen
zurücksetzen*. Dasselbe Menü hängt am Hinweis „Keine Änderungen", denn genau
dann ist keine Liste da, und genau dann bearbeitet man die `.gitignore`.

Im Menü *Projekt* steht derselbe Eintrag noch einmal, für das ausgewählte
Projekt. `_refresh_project_menu()` schaltet ihn bei jedem Öffnen des Menüs frei
oder grau, je nachdem, ob ein Projekt ausgewählt ist und sein Ordner existiert.

`project_menu()` baut das Menü, `_show_project_menu()` zeigt es. Getrennt, damit
sich die Einträge prüfen lassen, ohne dass ein Popup auf einen Klick wartet.

Der Editor ist bewusst ein schlichtes Textfeld: eine `.gitignore` ist eine Liste
mit Kommentaren und Gruppen, und jedes Formular würde genau das verlieren.
Zeilenenden werden beim Lesen gemerkt und beim Schreiben wiederhergestellt
(`ignore.read_file` / `ignore.write_file`). Eine unlesbare Datei erscheint
gesperrt, und `_save()` verweigert selbst dann, wenn der Knopf es nicht täte,
denn ein leeres Feld zu speichern löscht die Datei.

`git status` läuft mit `--untracked-files=all`. Ohne das fasst Git einen neuen
Ordner zu einer Zeile `ordner/` zusammen, die sich weder sinnvoll anhaken noch
vergleichen noch in Teilen ignorieren lässt.

## Dateien eines Stands (`ui/commit_files_dialog.py`, `gitops/snapshot.py`)

Doppelklick auf eine Zeile im Graph, oder der erste Eintrag im Rechtsklickmenü,
das ihn auch als Standard fett zeigt. `GraphView.files_requested` trägt die
Kennung, `MainWindow._show_commit_files()` öffnet das Fenster.

Links die Dateien mit Haken und dem `SelectAllBox` aus der Änderungsliste, rechts
ein eigener `DiffView`, der nur die gerade gewählte Datei zeigt. Die
Anzeigeoptionen kommen beim Öffnen aus dem Hauptfenster, Änderungen daran bleiben
im Fenster. Ein Submodul steht in der Liste, hat aber keinen Haken.

*Herunterladen…* fragt mit `QFileDialog` nach einem Ordner (erst *Downloads*,
danach `AppSettings.download_folder`) und meldet das Ergebnis im Streifen oben,
mit *Ordner öffnen*. *Aktuelle Version ersetzen…* ermittelt erst beim Klick, was
verloren ginge (`snapshot.at_risk`), und zeigt `RestoreConfirmDialog`: gefährdete
Dateien oben und rot, *Abbrechen* als Standardknopf. Nach dem Ersetzen schließt
das Fenster, das Hauptfenster wechselt zu *Änderungen* und liest neu.

`confirm_restore()` und `choose_folder()` sind eigene Methoden, damit Tests sie
ersetzen können, ohne dass ein modales Fenster auf einen Klick wartet.

## Ein Haken für alle (`ui/changes_panel.py`, `SelectAllBox`)

Statt der beiden Knöpfe *Alle auswählen* und *Auswahl aufheben* ein einziges
Ankreuzfeld mit drei Zuständen. Es trägt die Zahl als Beschriftung, dadurch ist
die ganze Zeile anklickbar und die Angabe steht nicht doppelt da.

`nextCheckState()` ist überschrieben: Qts eigenes Dreizustandsfeld läuft beim
Klicken durch die Mitte, und der mittlere Zustand ist hier nichts, was jemand
anfordert, sondern etwas, das die Dateiliste erzeugt. Ein Klick heißt also „alles",
außer es ist schon alles, dann heißt er „nichts".

Halb gefüllt gilt auch, wenn jede Datei angehakt ist, aber ein einzelner Block
draußen steht: beides ist dieselbe Antwort auf „kommt das alles in den Commit".
Das Theme brauchte dafür eine eigene Regel für `:indeterminate`, sonst sah der
mittlere Zustand aus wie der leere.

## Blockauswahl (`ui/diff_view.py`, `ui/changes_panel.py`)

Über jedem Block der Gegenüberstellung steht ein Häkchen, gezeichnet als Link im
Dokument, weil Rich Text kein Widget aufnimmt. Nur auf der neuen Seite: dasselbe
Häkchen in beiden Spalten läse sich wie zwei Schalter für eine Sache. Ein
abgewählter Block wird blass gezeichnet und verliert auch seine
Wort-Hervorhebung, sonst bliebe ein grünes Wort in einem sonst grauen Block
stehen und sagte das Gegenteil.

Die Auswahl selbst liegt im Fenster (`_hunk_selection`), nicht im Panel, weil sie
den Commit steuert und nicht die Darstellung. Die Dateiliste zeigt sie als halben
Haken.

## Zurücksetzen (`ui/revert_dialog.py`)

Jede Datei mit Namen und daneben, was mit ihr passiert. Die zu löschenden fett
und in `danger`, dazu darunter noch einmal ein Satz: eine Liste von Dateinamen
liest sich für sich genommen nicht als Warnung. *Abbrechen* ist der
Standardknopf, damit eine versehentliche Eingabetaste nichts vernichtet.

Der Bestätigungsknopf trägt `objectName("Danger")` und braucht danach ein
`unpolish`/`polish`: Qt hat den Knopf einer `QDialogButtonBox` bereits gestylt,
wenn man ihn bekommt, und ein nachträglich gesetzter Name erreicht das
Stylesheet nicht von allein.

Die Dateiliste im Änderungsfenster steht auf `ExtendedSelection`. Auswahl und
Haken sind zwei verschiedene Dinge: der Haken sagt, was in den nächsten Commit
kommt, die Auswahl, worauf der nächste Befehl wirkt. Ein Rechtsklick auf eine
nicht ausgewählte Zeile wählt erst sie allein aus, sonst würde ein Klick auf
eine Datei zwanzig andere treffen.

## Mit einem Server verbinden (`ui/link_remote_dialog.py`)

Adressfeld mit Vorschlag, ein Knopf, der den Server fragt, und ein Hinweisstreifen
mit dem Ergebnis. Die Auswahl darunter erscheint nur, wenn es etwas zu wählen
gibt, also wenn auf dem Server etwas liegt. Jede Änderung am Adressfeld wirft das
Ergebnis weg, denn eine Warnung über einen Server darf nicht für einen anderen
stehen bleiben.

Die Nachfrage läuft auf einem eigenen `QThread`, `done()` und `closeEvent()`
brechen ihn ab.

## Tags (`ui/tag_dialog.py`)

Liste, Feld, zwei Knöpfe. Löschen sagt im Text ausdrücklich, dass nur die lokale
Kopie gemeint ist.

## Anmelden (`ui/signin_dialog.py`)

Zwei Abschnitte untereinander, Browser und Token, beide immer sichtbar. Der
Token-Weg steht nicht hinter einem „Probleme?"-Link, denn er ist der einzige, der
ohne Einrichtung funktioniert. Ist keine OAuth-App eingetragen, ist der
Browser-Knopf aus und der Hinweis darüber sagt warum.

Beide Wege laufen durch dieselbe Prüfung, `viewer()`, bevor gespeichert wird. Die
Arbeit läuft je auf einem eigenen `QThread`; `done()` und `closeEvent()` brechen
ihn ab, denn der Device-Flow-Thread schläft die meiste Zeit zwischen zwei
Abfragen, und Qt bricht den Prozess ab, wenn ein Thread seinen Besitzer
überlebt.

Im Menü liegt das unter *Konto*: Anmelden, Abmelden, und darunter als nicht
anklickbarer Eintrag, wer gerade angemeldet ist.

## Anmeldung am Server (`services/git_credentials.py`)

`_do_push`, `_do_pull` und `_do_fetch` holen sich über `_credentials()` eine
Umgebung, die Git das gespeicherte GitHub-Token als Login reicht, und geben sie
an `gitops.remote` weiter. Der Scanner tut dasselbe für die Online-Prüfung.

Schlägt eine Anmeldung fehl, entscheidet `_report_sync()` über die Formulierung:
„Prüfe deine gespeicherten Zugangsdaten" ist der falsche Rat für jemanden mit
einem GitHub-Projekt und ohne Token, dort gibt es nichts zu prüfen, sondern
etwas nachzutragen.

## Änderungsbalken (`ui/change_map.py`)

Zwischen den beiden Spalten, als drittes Kind des `QSplitter` mit fester Breite
und Stretch-Faktor null, damit das Ziehen einer Trennlinie die Spalten bewegt und
den Balken in Ruhe lässt. Einspaltig sitzt derselbe Balken rechts neben dem
`QTextBrowser`.

Sichtbar nur, wenn die ganze Datei gezeigt wird: bei sechs Zeilen Umgebung ist
der Diff kurz genug, um zu scrollen.

## Unveränderter Text (`ui/diff_view.py`)

Der Schalter „Unveränderten Text zeigen" holt einen neuen Diff mit
`--unified=20` statt `--unified=3`, denn die Zeilen stehen nicht im vorhandenen.
Gezeichnet werden sie über `diff_context_quiet`, einen eigenen, blasseren Token.

## Kopfzeilen brechen um (`ui/widgets.py`, `FlowLayout`)

`SectionHeader`, die Projektzeile, die Leiste über der Gegenüberstellung und die
Commit-Zeile legen ihre Bedienelemente in ein `FlowLayout` statt in ein
`QHBoxLayout`. Bei Platz stehen sie in einer Zeile, sonst brechen sie um. Der
Grund ist kein Layout-Geschmack: Die Summe der Knopfbreiten war die Mindestbreite
des ganzen Fensters, 1993 Pixel auf Deutsch, und ein Fenster, das breiter sein
muss als der Bildschirm, verliert beim Fenstermanager seinen Maximieren-Knopf.
Jetzt sind es 934.

## Ausgegrauter Zustand (`config/theme.py`)

Jede Steuerung hat eine `:disabled`-Regel, auch die mit einer eigenen ID. Das ist
kein Schönheitsdetail: In einem Qt-Stylesheet schlägt ein ID-Selektor eine
Pseudoklasse, also gewann `QPushButton#Primary` gegen `QPushButton:disabled` und
der Commit-Knopf blieb kräftig blau, während er jeden Klick abwies. Drei Token
tragen das, `disabled_bg`, `disabled_text` und `disabled_border`, und
`tests/test_theme.py` rendert jede Steuerung in beiden Zuständen und vergleicht
die Pixel.

## Erscheinungsbild im Menü (`ui/main_window.py`)

Hell und Dunkel stehen als abhakbare Aktionen in einer `QActionGroup` unter
*Ansicht → Erscheinungsbild*. `_choose_theme()` speichert und ruft
`_apply_theme()`, das Stylesheet, `refresh_theme_aware()`, Sidebar, Graph und
Gegenüberstellung nachzieht. Der Einstellungsdialog kennt das Thema nicht mehr
und reicht den Wert unverändert durch, sonst würde ein Besuch dort die Wahl aus
dem Menü überschreiben.

## Repositories suchen (`ui/discover_dialog.py`)

Ordnerfeld mit *Durchsuchen…* und *Erneut suchen*, darunter ein unbestimmter
Fortschrittsbalken und eine Zeile mit der Zahl der angesehenen Ordner, dann die
Liste, dann *Alle auswählen* / *Auswahl aufheben* und die Kategorieauswahl.

Die Liste ist vorangehakt. Wer Branchly gerade installiert hat, will seine
Projekte darin haben, und zwei abzuwählen ist weniger Arbeit als zwanzig
anzuhaken. Einträge, die Branchly schon kennt, stehen mit dabei, tragen den
Vermerk *bereits in Branchly* und lassen sich nicht anhaken.

Der Balken ist absichtlich unbestimmt: wie viele Ordner noch kommen, weiß man
erst, wenn man sie durchlaufen hat, und eine erfundene Prozentzahl ist schlechter
als keine.

## Tooltips

Jedes Bedienelement, dessen Beschriftung die Frage „was macht das" offen lässt,
trägt einen Tooltip. Die Texte liegen wie alles andere in `locales/` unter dem
Präfix `tip.`, damit sie übersetzbar sind und an einer Stelle stehen.

Zwei Regeln dafür:

- **Ein Tooltip wiederholt nie die Beschriftung.** „Speichern" als Erklärung für
  einen Knopf namens „Speichern" ist verschwendeter Platz. Gesagt wird, was
  passiert, und wo es sich lohnt auch, was *nicht* passiert.
- **Ein abgeschalteter Knopf begründet sich.** Der Commit-Knopf ohne Kurzfassung,
  der Merge-Knopf bei einem Entwurf, eine Merge-Methode, die das Repository
  abgeschaltet hat: der Tooltip nennt jeweils den Grund.

Abgesichert ist das von `tests/test_tooltips.py`: ein Schlüssel, den es im
Katalog nicht gibt, würde als roher Schlüsselname im Tooltip landen, ohne dass
irgendetwas abstürzt, und ein später hinzugefügtes Bedienelement hätte einfach
keinen. Der Test prüft beides.

## Farben

Kein Widget enthält einen Hex-Wert. Alles kommt aus `config/theme.py`:

| Gruppe | Beispiele |
|---|---|
| Chrome | `window_bg`, `surface`, `text`, `border`, `accent` |
| Semantik | `success`, `warning`, `danger`, `info` (+ `_bg` für Badges) |
| Diff | `diff_added_bg`, `diff_removed_bg`, `diff_word_added_bg`, `diff_gutter_bg` |
| Dateistatus | `status_modified`, `status_added`, `status_deleted`, `status_conflict` |
| Graph | `graph_lanes` (8 Farben), `graph_head_ring`, `graph_node_border` |
| Konflikt | `conflict_ours_bg`, `conflict_theirs_bg`, `conflict_result_bg` |
| Prüfungen | `check_pass`, `check_fail`, `check_pending`, `check_neutral` |

## Screenshots

- `screenshots/main-window-dark.png`, `main-window-light.png`
- `screenshots/graph-dark.png`, `graph-light.png`
- `screenshots/conflict-assistant-dark.png`, `conflict-assistant-light.png`
- `screenshots/github-panel-dark.png`, `github-panel-light.png`
- `screenshots/binary-comparison-dark.png`, `binary-comparison-light.png`
- `screenshots/discover-dark.png`, `discover-light.png`
- `screenshots/signin-dark.png`, `signin-light.png`

Neu erzeugen:

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python scripts/generate_screenshots.py
```

Das Skript baut ein Demo-Repository mit Branch, Merge und offenen Änderungen und
wirft es danach weg.

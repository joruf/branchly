# Branchly: Technische Dokumentation

## Grundentscheidung: Git macht die Arbeit

Branchly implementiert Git nicht nachträglich, sondern ruft das installierte
`git`-Binary auf, dasselbe, was GitHub Desktop über *dugite* tut. Der Grund ist
nicht Bequemlichkeit: Gits Verhalten bei Credential-Helpern, Hooks, `.gitattributes`,
sparse-checkout, Zeilenenden und Submodulen ist die Referenz, und jede
Reimplementierung weicht irgendwo davon ab. `pygit2`/libgit2 wurde deshalb
verworfen, `GitPython` ist selbst nur ein Subprocess-Wrapper und hätte nichts
beigetragen.

Die Folge: die einzige heikle Stelle ist der Übergang von Benutzereingabe zur
Kommandozeile. Genau dort liegt die gesamte Härtung, in einem Modul.

## Schichten

```
run.py                     Bootstrap: Argumente, Sprache, Theme, QApplication
├── config/                AppSettings (JSON) + Theme-Token
├── i18n.py + locales/     Übersetzungen
├── models/                Reine Daten: RepoEntry, Category, Sortierung
├── gitops/                Die EINZIGE Schicht, die git aufruft
├── github_api/            REST-Client, Token-Ablage, Antwortmodelle
│   ├── http.py            Transport: Cache, Paginierung, Rate-Limit, Fehler
│   ├── repos/issues/…     je eine Gruppe von Endpunkten, als Mixin
│   └── client.py          setzt die Gruppen zu einer Klasse zusammen
├── services/              Registry, Scanner, Scheduler, Puller, Updater, Login
└── ui/                    Qt-Widgets; kennt gitops, aber nie subprocess
```

Regeln, die die Struktur tragen:

- **Nur `gitops/runner.py` startet einen Prozess.** Kein Widget, kein Service.
- **`ui/` parst keine Git-Ausgabe.** Das Parsen liegt in `gitops/`, damit es ohne
  laufendes Qt testbar ist: die Diff-Tests brauchen kein Fenster.
- **`gitops/` kennt kein Qt.** Der komplette Git-Kern ist mit `unittest` gegen
  Wegwerf-Repos prüfbar.
- **`models/` kennt nichts.** Reine Dataclasses mit defensivem `from_dict`.

## Die Sicherheitsschicht

### `gitops/runner.py`

Jeder Git-Aufruf geht durch `run()`. Dort und nur dort:

| Maßnahme | Warum |
|---|---|
| `subprocess.run([...], shell=False)` | Argumentliste statt Kommandostring, Quoting kann nicht schiefgehen |
| Kein NUL-Byte in Argumenten | Trennt in C-Strings vorzeitig ab |
| `--upload-pack`, `--receive-pack`, `--exec` werden abgewiesen | Kein Branchly-Kommando braucht sie; tauchen sie auf, kam sie aus ungeprüfter Eingabe |
| `-c protocol.ext.allow=never` vor jedem Subkommando | Der `ext`-Transport führt Kommandos aus |
| `GIT_TERMINAL_PROMPT=0` | Sonst hängt der Prozess an einem unsichtbaren Prompt |
| `LC_ALL=C`, `LANG=C` | Parsen darf nicht von der Locale abhängen |
| `GIT_PAGER=cat`, `GIT_EDITOR=true` | Kein interaktives Etwas |
| Timeout auf allem | Ein hängendes git darf das Fenster nicht einfrieren |
| `--no-optional-locks` bei Lesekommandos | Ein Hintergrund-Scan streitet nicht mit dem git des Nutzers um die Index-Sperre |

**Bewusst nicht gesetzt: `GIT_PROTOCOL_FROM_USER=0`.** Das hätte auch lokale Pfade
und Netzlaufwerke blockiert, was ein Test aufgedeckt hat. Der `ext`-Transport ist
doppelt abgesichert (URL-Prüfung + `protocol.ext.allow=never`), die Variable hätte
nur Funktionalität gekostet.

### `gitops/remote_url.py`

Klassifiziert jede Adresse, bevor Git sie sieht. Abgewiesen wird:

- **Steuerzeichen, insbesondere `\r` und `\n`.** Gits Credential-Protokoll ist
  zeilenbasiert; ein eingeschmuggeltes `\r` kann eine Zeile früher beenden, als das
  lesende Programm denkt, und Zugangsdaten für Host A an Host B geben. Das ist
  CVE-2025-23040 in GitHub Desktop, Teil der „Clone2Leak"-Serie.
- **`ext::`** und jedes andere `wort::`-Präfix (Transport-Helper führen Kommandos aus).
- **`--upload-pack=`, `--receive-pack=`, führender Bindestrich.**
- **Hostnamen, die mit `-` beginnen**: SSH liest die als Option. Auch das kam aus
  einem Test, nicht aus dem Entwurf.

Die Unterscheidung „Tippfehler" gegen „gecraftet" wird an die UI weitergegeben, damit
ein Vertipper keine Sicherheitswarnung auslöst.

### `gitops/refname.py`

Prüft Branch-, Tag- und Revisionsnamen nach den Regeln von `git check-ref-format`
plus einem Zusatz: **ein führender Bindestrich ist immer verboten**. Ein Branch
namens `--upload-pack=x` wäre sonst auf der Kommandozeile eine Option.

`suggest_branch_name()` macht aus Prosa einen gültigen Namen und ist so gebaut,
dass es nie einen ungültigen zurückgibt, und das ist eigens getestet.

### Zugangsdaten

Branchly speichert **keine** Git-Zugangsdaten. Git-Operationen nutzen den
konfigurierten Credential-Helper des Nutzers. Nur das GitHub-API-Token wird
gespeichert, und zwar über `keyring` im Schlüsselspeicher des Systems. Ist keiner
verfügbar, bleiben die GitHub-Funktionen aus. Es gibt bewusst **keinen** Rückfall
auf eine Datei.

## Nennenswerte Implementierungen

### Klonen in ein nicht-leeres Verzeichnis

`git clone` verweigert ein nicht-leeres Ziel grundsätzlich. Der Ersatz ist der
lange Weg: `git init` → `git remote add` → `git fetch` → `git checkout`. Gits
Checkout weigert sich, eine vorhandene ungetrackte Datei zu überschreiben, genau
die Zusicherung, die der Warndialog vorher ausspricht. Scheitert ein Schritt, wird
das gerade erzeugte `.git` wieder entfernt, damit kein halbfertiges Repository
zurückbleibt.

### Konflikte

Grundlage sind die Index-Stufen, die Git schon angelegt hat: `:1:` gemeinsame
Basis, `:2:` unsere Fassung, `:3:` ihre. Die drei gehen durch
`git merge-file --diff3`, also durch **Gits eigenen Merge-Algorithmus**; das
Ergebnis mit Markern wird geparst und in Regionen zerlegt.

Ein eigener 3-Wege-Merge wäre schwieriger und weniger verlässlich gewesen. Die
Marker selbst erreichen die UI nie, sie werden im Parser verbraucht.

### Graph-Layout

`git log --topo-order` liefert Commits mit Eltern-IDs; die Lane-Zuordnung passiert
in `gitops/history.py`: jede Lane merkt sich, auf welchen Commit sie wartet. Ein
Commit übernimmt die Lane, die auf ihn wartete, gibt sie an seinen ersten Eltern
weiter und weist weiteren Eltern eine eigene zu, freie Slots vor neuen.

Gezeichnet wird von einem `QStyledItemDelegate` in Spalte 0 eines `QTreeWidget`.
Das bringt Auswahl, Tastaturnavigation, Scrollen und Kontextmenüs kostenlos mit;
zu tun bleibt nur das Malen.

### Diff-Rendering

Als HTML in einem `QTextBrowser`, nicht als eigengemalte Fläche: ein Diff ist genau
das, wofür Markup gut ist. Die Renderer sind **reine Funktionen**
(`render_side_by_side`, `render_unified`, `render_many`) und werden ohne Fenster
getestet, inklusive Escaping, das dort ausdrücklich geprüft wird.

Wort-Ebene über `difflib.SequenceMatcher` auf Wort-Token, nicht auf Zeichen: ein
geänderter Identifier leuchtet als ein Block statt als Buchstabensalat.

### Hintergrund-Scans

`services/scheduler.py` hält einen `QThreadPool` mit **vier** gleichzeitigen
Prozessen. Zwanzig Repos auf einmal würden kurz die Maschine sättigen und das
Fenster ruckeln lassen, also das Gegenteil von hilfreich. Ein zweiter Batch wird
abgewiesen, solange einer läuft, statt sich einzureihen.

Ordner und Server haben je einen eigenen `ScanCoordinator` und Timer, damit die
langsame Frage an die Server nie den Blick auf die Festplatte verzögert.
`scanner.apply_result` führt beide zusammen: Eine reine Ordnerprüfung behält, was
der Server zuletzt sagte, solange der HEAD derselbe ist, und eine veraltete
Serverantwort ergänzt nur die Serverzahlen. Nach einer Serverprüfung holt
`puller.pull_one` die Neuigkeiten, wenn `auto_pull` eingeschaltet ist.

### branchly-cli (`services/ai_cli.py`, `services/ai_drafts.py`)

`run.py cli …` läuft ohne Qt. Befehl und Fenster sprechen über Dateien: je Projekt
ein Vorschlag als JSON in `drafts/` im Konfigurationsordner, den das Fenster mit
`QFileSystemWatcher` beobachtet. Kein Server, kein Port, und jede Seite
funktioniert ohne die andere. Die Erlaubnisse stehen in `settings.json` und
gelten nur bei ausdrücklichem `true`.

Der Online-Teil nutzt `git ls-remote`. Das ist rein lesend: ein automatischer Scan
kann die Refs des Nutzers nicht bewegen. `fetch` und `pull` laufen nur auf
ausdrücklichen Wunsch oder wenn `auto_pull` eingeschaltet ist.

### Alle Projekte auf einmal holen

`services/puller.py` (Qt-frei, also ohne Fenster testbar) plus `PullCoordinator` in
`services/scheduler.py` für den Thread-Pool. Drei gleichzeitige Prozesse, nicht vier
wie beim Scan: jeder Pull ist ein voller Fetch **plus** ein Schreibvorgang im
Arbeitsbaum.

Die eine Entscheidung, auf der alles ruht: **`git pull --ff-only`**. Bei einem
Projekt schaut der Nutzer hin und entscheidet; bei zwanzig nicht. Ohne `--ff-only`
könnte ein Lauf zwanzig Merge-Commits bauen und in fünf Ordnern einen offenen
Konflikt hinterlassen, genau das, was Branchly nie ohne Rückfrage tun darf. Mit
`--ff-only` lehnt git ab und lässt HEAD stehen, wo es stand. `tests/test_pull_all.py`
prüft beides an echten Klon-Paaren, inklusive „der Einzel-Button merged weiter".

`blocking_reason()` nennt vorab *einen* Grund, sortiert danach, was der Nutzer am
ehesten hören muss: Konflikt → laufender Vorgang → Detached HEAD → unfertige Arbeit
→ kein Upstream → eigene Commits. Eigene Commits werden dabei aus `state.ahead`
erkannt, nicht aus einer Fehlermeldung von git: „dein Branch ist auseinandergelaufen"
ist eine Aussage, die Branchly selbst treffen kann.

Übersprungene Projekte bekommen trotzdem ein `fetch`. Fetch schreibt nur in die
Tracking-Refs und lässt den Arbeitsbaum unberührt, dadurch stimmt hinterher das
Badge, statt nach dem Lauf veraltet dazustehen.

Der Dialog ist modal, und während der Lauf schreibt, ist *Schließen* gesperrt. Das
ist die einzige Massenaktion in Branchly, die in Arbeitsbäume schreibt; solange ein
Worker in einem Projekt steckt, darf niemand daneben einen Push starten.

### Selbst-Update

`services/updater.py`. Für einen Checkout ist „neuer" der Head-Commit von
`main` (Releases gibt es nur für das Einzeldatei-Programm, siehe
[Single-file executable](#single-file-executable-frozen-mode)): `GET /repos/joruf/branchly/commits/main`
liefert ihn, `git rev-parse HEAD` liefert den eigenen. Kein Versionsvergleich, keine
Semantik, nichts, was falsch sortieren kann.

Ungleiche Commits heißen aber **nicht** „hinterher". Wer an Branchly arbeitet, sitzt
auf einem eigenen, noch nicht gepushten Commit. Die reine Ungleichheit hätte dem
ein Phantom-Update gemeldet, das kein `pull` je einlösen kann. Deshalb entscheidet
`_is_behind()` in drei Stufen:

1. `GET /compare/{local}...{remote}` → `ahead_by` ist die verbindliche Antwort.
   `0` heißt: der Server hat nichts, was hier fehlt.
2. Antwortet der Vergleich nicht (404, weil GitHub den lokalen Commit nie gesehen
   hat), fragt `git merge-base --is-ancestor` lokal nach. Vorher prüft
   `git cat-file -e`, ob das Objekt überhaupt da ist.
3. Ist beides nicht zu haben, bleibt die Ungleichheit als letzte Auskunft.

Derselbe `/compare`-Aufruf liefert die Commit-Betreffzeilen für **Was ist neu**.
Ein Betreff wäre eine schlechte Antwort, wenn zwölf Commits dazwischenliegen: der
Nutzer sähe den letzten und erführe von den anderen nie. Angezeigt werden höchstens
`UPDATE_MAX_CHANGES` Zeilen, gezählt wird trotzdem alles.

Der Fund selbst liegt in `settings.json` (`update_remote_commit`,
`update_remote_summary`). Ohne das wäre „Jetzt nicht" faktisch „24 Stunden nicht":
die Drosselung verhindert die nächste Abfrage, und ein Neustart hätte den Streifen
nicht zurückgebracht. Beim Start wird der gemerkte Commit ohne Netz gegen `HEAD`
gehalten; passt er, erscheint der Streifen wieder, ist er installiert, wird er
vergessen. Ein Klick auf *Installieren* prüft neu, das holt die Änderungsliste und
bestätigt, dass das Update überhaupt noch aussteht.

Bewusst **nicht** über `github_api/client.py`: der Client dreht sich um das Token
des Nutzers, dessen Pull Requests und einen ETag-Cache. Die Update-Prüfung stellt
eine anonyme Frage zu einem öffentlichen Repo und darf dabei weder das Rate-Limit
des Nutzers verbrauchen noch sein Token sehen. `tests/test_updater.py` prüft, dass
kein `Authorization`-Header rausgeht.

Zwei Wege beim Einspielen, automatisch gewählt:

| Weg | Wann | Schutz |
|---|---|---|
| `git pull --ff-only` | Es gibt ein `.git` (der Normalfall) | `git status --porcelain` muss leer sein; `--ff-only` scheitert an eigenen Commits statt sie zu begraben |
| Branch-ZIP über den Ordner | Kein `.git` | `.git`, `.venv`, `settings.json`, `repos.json` werden nie überschrieben; Größenlimit beim Download; Zielpfade müssen innerhalb der Installation liegen |

Der Neustart ist das Letzte, was der Prozess tut: `ui/update_dialog.py` setzt nur
`restart_wanted`, das Fenster schließt normal, `run.py` ruft danach
`updater.restart()`. Dateien unter einem laufenden Python zu ersetzen ist harmlos
(die Module sind längst geladen), ein Neustart mitten in der Event-Loop nicht.
Unter POSIX ersetzt `os.execve` den Prozess, unter Windows startet ein Kind mit
`pythonw.exe` und `CREATE_NO_WINDOW`. In beiden Fällen wird `BRANCHLY_REEXEC` aus
der Umgebung entfernt, sonst würde das Kind seine venv nicht mehr betreten.

Die Prüfung beim Start läuft verzögert (4 s) auf einem Worker-Thread und schweigt,
wenn sie scheitert: sie läuft auch ohne Netz, und ein Dialog darüber wäre Lärm.
Der Zeitstempel der letzten *erfolgreichen* Prüfung liegt in `settings.json`;
gescheiterte Prüfungen setzen ihn nicht, damit eine Woche offline nicht als
„geprüft" durchgeht.

### Die GitHub-Schicht

`github_api/` ist in Transport und Endpunkte getrennt. Der Transport (`http.py`)
beantwortet eine Frage an genau einer Stelle: was passiert, wenn der Server etwas
anderes sagt als „bitte sehr". Die Endpunktmodule beschreiben nur, wonach gefragt
wird, und werden als Mixins zu `GitHubClient` zusammengesetzt.

Fünf Dinge erledigt der Transport:

| Maßnahme | Warum |
|---|---|
| ETag-Cache | Die häufige Frage „gibt es Neues" kostet meist nur ein 304 |
| Jeder Schreibzugriff leert den Cache | Eine Liste, die vor einer Sekunde stimmte, stimmt nach einem Anlegen nicht mehr |
| Paginierung über den `Link`-Header | Wer „alle Issues" will, soll nicht wissen müssen, dass eine Seite bei 100 endet |
| Statuscode plus GitHubs eigener Satz | „name already exists on this account" ist brauchbar, „etwas ging schief" nicht |
| Timeout auf allem | Ein langsames Netz darf keinen Worker-Thread länger blockieren als nötig |

**Rate-Limit wird als Zustand geführt, nicht als Fehler.** Sagt GitHub „warte",
hört der Client auf zu fragen und meldet, wie lange. Ein 403 ist dabei doppeldeutig
(fehlende Berechtigung oder verbrauchtes Kontingent), unterschieden wird über den
Header `X-RateLimit-Remaining`, nicht über den Status.

**GraphQL nur, wo REST nichts anbietet.** Einen Entwurf als bereit zu markieren
gibt es ausschließlich als GraphQL-Mutation. Deswegen kennt der Transport
`graphql()`, und deswegen prüft der dortige Code den Antwortkörper statt des
Status: GraphQL antwortet auch auf Fehler mit 200.

**Ergebnisse sind einheitlich.** Jeder Aufruf gibt ein `ApiResult` zurück, mit
`ok`, Nutzlast, Übersetzungsschlüssel, GitHubs eigenem Satz und der Wartezeit bei
einem Limit. Die vier ursprünglichen Lesemethoden (`viewer`, `pull_requests`,
`issues`, `check_state`) behalten ihre alte Signatur, damit bestehende Aufrufer
unverändert bleiben.

### Umbenannte Repositorys (`services/github_rename.py`)

GitHub beantwortet `GET /repos/<alt>/<name>` mit einem 301 auf
`/repositories/<id>`, `requests` folgt dem, und die Antwort trägt den heutigen
`full_name`. Branchly fragt ohnehin nach dem Repository, sobald ein Projekt
geöffnet wird (`_fetch_github_context`). Erkennen kostet also keinen zusätzlichen
Aufruf, nur einen Vergleich in `_follow_github_rename()`.

- `detect()` vergleicht exakt, auch die Schreibweise: eine geänderte Groß- und
  Kleinschreibung ist eine gewollte Umbenennung.
- `remote_url.with_github_slug()` ersetzt nur Besitzer und Name. Schema, Benutzer
  vor dem Host und ein `.git` am Ende bleiben, ein Name außerhalb von
  `[A-Za-z0-9._-]` wird nicht in eine Adresse geschrieben.
- `apply()` liest die Adresse vorher noch einmal und verweigert, wenn sie nicht
  mehr die ist, aus der die Umbenennung berechnet wurde. Eine `pushurl` zieht nur
  mit, wenn sie auf den alten Namen zeigte.
- Der Anzeigename in der Projektliste folgt nur, wenn er genau der alte
  Repository-Name war. Der Ordner wird nie umbenannt.

Ohne Anmeldung gibt es kein Erkennen: ein privates Repository beantwortet GitHub
ohne Token mit 404, nicht mit einer Weiterleitung.

### GitHub-Aufrufe und der UI-Thread

Qt zeichnet nichts, solange ein Slot läuft, also ruft kein Widget den Client
direkt auf. `ui/github_worker.py` nimmt den Aufruf entgegen, führt ihn auf einem
QThread aus und liefert das Ergebnis per Signal zurück.

Der Runner arbeitet **einen Aufruf nach dem anderen** ab. Das ist kein
Kompromiss bei der Geschwindigkeit, sondern der Zweck: ein Schreibzugriff leert den
Cache, und würde die nachfolgende Liste den Schreibzugriff überholen, sähe der
Nutzer den Stand von vor seiner eigenen Änderung.

Ein Aufruf, der beim Schließen noch läuft, wird nicht abgewartet. Sein Ergebnis
wird verworfen, denn ein Panel, das es nicht mehr gibt, kann nichts mehr anzeigen,
und ein Fensterschließen 15 Sekunden am Request hängen zu lassen wäre schlimmer als
ein verschwendeter Request.

### Was beim Löschen eines Repositories anders ist

Alles andere in Branchly ist wiederherstellbar: eine verworfene Änderung, ein
gelöschter Branch, ein zurückgesetzter Commit. Ein gelöschtes Repository nicht.
Deshalb ist die Bestätigung dort von anderer Art als überall sonst: der
vollständige Name muss eingetippt werden, genau wie in GitHubs eigener Oberfläche,
und der Knopf bleibt bis dahin gesperrt. Lokal wird nichts angefasst, Branchly
fragt danach nur, ob der Eintrag aus der Projektliste verschwinden soll.

### Die Gegenüberstellung als zwei Ansichten

Vorher war „Nebeneinander" **eine** HTML-Tabelle mit vier Spalten in einem
`QTextBrowser`. Das war weniger Code und hatte einen Fehler, der erst bei wenig
Platz auffällt: ein Widget hat einen waagerechten Scrollbalken. Wurde das Panel
schmal, war entweder eine Seite abgeschnitten oder man musste die ganze Tabelle
schieben, um eine lange Zeile rechts zu lesen.

Jetzt sind es zwei Dokumente in zwei `QTextBrowser` in einem `QSplitter`
(`ComparisonPanes`). Damit das funktioniert, müssen drei Dinge stimmen:

| Punkt | Lösung |
|---|---|
| Die Seiten müssen auf gleicher Höhe bleiben | Beide rendern eine Zeile pro Paar aus `pair_lines()`, Leerzeilen eingeschlossen. Eine leere Zelle bekommt `&nbsp;`, sonst fällt die Zeile in sich zusammen und die Hälften laufen auseinander |
| Waagerecht soll gemeinsam gescrollt werden | Jede Seite treibt die andere an, in beide Richtungen |
| Ein gesetzter Wert löst dasselbe Signal wieder aus | Ein Wächter-Flag statt Verbinden und Trennen |

**Die Falle dabei war eine Tabellenzeile mit `colspan`.** Qts Textengine gibt bei
einer Zeile, die beide Spalten überspannt, die Spaltenbreiten auf und schenkt der
Zeilennummernspalte ein Drittel der Fläche, wodurch der Code rechts aus dem Bild
läuft. Weder `width:1%` noch `width:52px` noch das `width`-Attribut helfen
dagegen. Die Kopfzeilen der Panes bestehen deshalb aus zwei echten Zellen, eine
leere Gutter-Zelle und der Text. Ein Test misst, wo die zweite Spalte beginnt,
damit das nicht unbemerkt zurückkommt.

### Die gemerkte Dateiauswahl

Gespeichert wird in `repos.json` pro Projekt, und zwar **was abgewählt wurde**,
nicht was angehakt ist. Der Unterschied ist nicht kosmetisch: alles ist per
Vorgabe angehakt, also braucht eine neu aufgetauchte Datei keinen Eintrag, um
dabei zu sein. Die umgekehrte Speicherung müsste jede neue Datei erst eintragen
und wäre bei jedem Scan zu pflegen.

Die Menge lebt im Panel und nicht in der Liste, damit eine Abwahl überlebt, dass
die Datei zwischendurch gar nicht in der Liste steht. Aufgeräumt wird nur an
einer Stelle: nach einem Commit vergisst `forget_selection()` genau die Pfade,
die drin waren.

### `.gitignore` schreiben

`gitops/ignore.py` schreibt die Datei selbst, denn git hat dafür kein Kommando.
Zwei Details, die man einmal falsch macht:

- **Ein Dateiname ist kein Muster.** `*`, `?`, `[`, ein führendes `#` und ein
  führendes `!` sind Syntax. Eine Datei namens `report[2].txt` braucht Maskierung,
  sonst trifft der Eintrag etwas anderes oder nichts. Ein Test schreibt den
  erzeugten Eintrag und lässt `git check-ignore` bestätigen, dass die echte Datei
  danach ignoriert wird.
- **Zeilenenden.** Die Datei wird mit `newline=""` gelesen, weil Python sonst CRLF
  beim Lesen zu LF macht. Ohne das hängt an eine CRLF-Datei ein LF an, und der
  nächste Diff zeigt die ganze Datei als geändert.

Ob etwas *schon* ignoriert ist, kann nur git beantworten, denn dafür zählen alle
`.gitignore` nach oben, `.git/info/exclude` und die globale Ausschlussdatei. Das
geht über `git check-ignore`.

### Alte Fassungen holen

`gitops/snapshot.py` liest die Dateien eines Commits und holt sie heraus.

- **Liste:** `git show --raw -z --first-parent -M`, nicht `--name-status`, weil
  nur die rohe Form den Dateimodus trägt, und der unterscheidet Datei, Link und
  Submodul. Die Zeilenzahlen kommen aus einem zweiten Aufruf mit `--numstat`. Ein
  Merge wird gegen den ersten Elternteil gelesen, wie sein Diff auch.
- **Welche Fassung:** die Datei nach dem Commit. Eine gelöschte Datei hat keine,
  dann gilt `<commit>^`, die letzte, die es gab (`source_revision`).
- **Herunterladen:** `git cat-file --filters <rev>:<pfad>` wendet Zeilenenden und
  Smudge-Filter wie Git LFS an, also landet die Datei so auf der Platte, wie ein
  Checkout sie schreiben würde. Fehlt ein Filter auf dem Rechner, gilt der rohe
  Blob. Ziel ist ein neuer Ordner `<projekt>-<kurz-id>`, bei Bedarf mit `-2`, damit
  ein zweiter Download nie einen ersten überschreibt, der inzwischen bearbeitet
  sein kann. `is_safe_path` weist absolute Pfade und `..` ab, bevor geschrieben
  wird. Das Ausführbar-Bit wird übernommen, Links und Submodule nicht geschrieben.
- **Ersetzen:** `git restore --source=<rev> --worktree`, der Index bleibt
  unberührt, das Ergebnis ist eine gewöhnliche Änderung. Jeder Pfad geht als
  `:(literal)<pfad>` hinein, sonst ersetzt `x*y.txt` auch `xAy.txt`. Die Pfade
  laufen in Gruppen zu 100; scheitert eine Gruppe, wird sie Datei für Datei
  wiederholt, damit genau die eine schlechte Datei als gescheitert gemeldet wird.
- **Was verloren ginge:** `at_risk` meldet Pfade aus `git status` (geändert,
  vorgemerkt, neu, Konflikt) und Dateien auf der Platte, die git gar nicht verfolgt,
  auch ignorierte. Deren Inhalt hat sonst niemand.

### Dateien ohne vergleichbare Zeilen

`gitops/blobs.py` beantwortet für beide Seiten einer Gegenüberstellung zwei Fragen:
wie groß ist diese Fassung, und wann ist sie entstanden. Das Unangenehme daran ist,
dass die beiden Seiten selten dasselbe Ding sind:

| Seite | Größe | Datum |
|---|---|---|
| Arbeitsverzeichnis | `os.stat` | `st_mtime` |
| Commit | `git cat-file -s <rev>:<pfad>` | `git log -1 --format=%ct <rev> -- <pfad>` |
| Index | `git cat-file -s :<pfad>` | `mtime` aus `git ls-files --debug` |

Ein Blob hat **kein** eigenes Datum. Das einzig sinnvolle Datum für eine
committete Fassung ist das des Commits, der den Pfad zuletzt angefasst hat, und
genau das wird genommen. Der Index ist die eine Stelle, an der git einen
Dateisystem-Zeitstempel führt, deshalb gibt es dort überhaupt eine Antwort.

**Wo sich kein Datum ermitteln lässt, steht ein Strich.** Ein erfundener
Zeitstempel in einer Gegenüberstellung ist schlimmer als eine Lücke.

Welche zwei Fassungen ein Vergleichsziel meint, steht in `comparison_sides()` an
einer Stelle, statt an jeder Aufrufstelle neu abgeleitet zu werden.

Vorschaubytes werden nur für Bilder gelesen und nur bis `MAX_PREVIEW_BYTES`. Ein
dreißig Megabyte großes Bild würde ohnehin auf ein paar hundert Pixel skaliert;
es dafür ganz in den Speicher zu lesen wäre kein guter Handel. Dass die Vorschau
deswegen fehlt, wird gesagt, nicht als leeres Feld gezeigt.

### Die Statuszeichen in der Dateiliste

`CHANGE_GLYPHS` steht in `gitops/status.py`, direkt neben den Zustandskonstanten,
damit die Oberfläche nie selbst Statusbuchstaben auf Zeichen abbildet.

Gezeichnet werden sie von `StatusGlyphDelegate` (`ui/changes_panel.py`), nicht von
einem Widget pro Zeile. Der Grund ist die Ankreuzbox: die zeichnet die Ansicht
selbst, und ein `setItemWidget` pro Zeile hieße, sie nachzubauen. Das Delegate
verkleinert zuerst das Textrechteck um die Breite des Zeichens, sonst liefe ein
langer Pfad darunter hindurch statt vorher gekürzt zu werden.

### Tooltips

Die Texte stehen in `locales/` unter dem Präfix `tip.`, nicht im Code. Gesetzt
werden sie direkt beim Bau des Widgets, damit man beim Hinzufügen eines
Bedienelements darüber stolpert.

Drei Fehler kann man dabei machen, und keiner davon stürzt ab:

| Fehler | Was der Nutzer sieht | Was ihn findet |
|---|---|---|
| Schlüssel fehlt im Katalog | den rohen Schlüsselnamen, etwa `tip.pr_merge` | `test_tooltips.py`, Abgleich Code gegen Katalog |
| Neues Bedienelement ohne Tooltip | gar nichts | `test_tooltips.py`, Abdeckung der dauerhaft sichtbaren Bereiche |
| Schlüssel zweimal vergeben | den Text des *anderen* Elements | `test_i18n.py`, `_duplicate_keys()` |

Der dritte ist der unangenehmste und ist beim Bauen tatsächlich passiert:
`tip.repo_name` war zweimal definiert, einmal für die Projektbezeichnung in der
Kopfzeile und einmal für das Namensfeld beim Anlegen. JSON behält stillschweigend
den letzten, also erklärte die Kopfzeile plötzlich die erlaubten Zeichen eines
Repository-Namens. Beide Schlüsselmengen waren dabei vollständig und identisch,
der vorhandene Paritätstest konnte das nicht sehen. Deshalb liest der neue Test
die Datei roh statt geparst.

### Repositories auf der Festplatte finden

`services/discovery.py` durchläuft einen Ordner und meldet jedes Arbeitsverzeichnis
darunter. Drei Entscheidungen bestimmen das Modul:

- **Der Durchlauf startet nie git.** Git zu jedem Verzeichnis zu befragen hieße
  ein Prozess pro Kandidat, und ein Home-Verzeichnis hat Zehntausende. Erkannt
  wird ein Arbeitsverzeichnis am `.git`-Eintrag, Branch und Remote werden direkt
  aus `.git/HEAD` und `.git/config` gelesen. Gemessen auf dieser Maschine: 42
  Repositories aus 4740 Ordnern in 1,6 Sekunden.
- **In ein gefundenes Repository wird nicht hineingegangen.** Sonst wären
  Submodule und Vendor-Verzeichnisse eigene Projekte.
- **Was sich nicht lesen lässt, wird übersprungen, nicht gemeldet.** Ein
  Home-Verzeichnis hat immer ein paar Ordner ohne Leserecht, und keiner davon ist
  ein Problem des Nutzers.

Der Durchlauf benutzt `os.scandir` mit einem expliziten Stapel statt Rekursion,
folgt keinen Symlinks (`follow_symlinks=False`) und merkt sich aufgelöste Pfade,
damit ein Symlink zurück nach oben nicht denselben Baum zweimal durchläuft.

**`.git` ist nicht immer ein Verzeichnis.** Bei einem Submodul und bei einer
verknüpften Worktree ist es eine Datei mit `gitdir: <pfad>`, und Branch und Remote
liegen dort. `resolve_git_dir()` löst das auf, auch für relative Pfade.

**Der Branchname verliert nur `refs/heads/`.** Am letzten Schrägstrich zu trennen
wäre bequemer und macht aus `feature/login` den Branch `login`, was ein anderer
Branch ist. Das ist beim Bauen tatsächlich passiert und im Screenshot aufgefallen.

### Wann sich die Suche von selbst meldet

Beim ersten Start mit leerer Projektliste, genau einmal, gesteuert über
`discovery_offered` in den Einstellungen.

Ausgelöst wird das aus `showEvent`, nicht aus dem Konstruktor. Ein Fenster, das
gebaut, aber nie gezeigt wurde, hat niemanden davor, den man fragen könnte, und
genau das ist die Lage in den Tests und im Screenshot-Skript. Im Konstruktor
öffnete der Timer dort einen modalen Dialog, auf dessen Klick niemand wartete,
und die Testsuite blieb stehen.

### Wann von selbst aktualisiert wird

Neben dem Intervall und dem Start lösen zwei weitere Dinge eine Aktualisierung
aus, und beide tut der Nutzer nebenbei statt absichtlich. Genau deshalb brauchen
sie eine Bremse.

**Fenster bekommt den Fokus** (`changeEvent`, `QEvent.Type.ActivationChange` plus
`isActiveWindow()`). Liest das ausgewählte Projekt neu, erzeugt die
Gegenüberstellung neu und stößt einen Scan an. Gedrosselt über `RefreshThrottle`
auf höchstens alle zwei Sekunden: zwischen Editor und Branchly hin und her zu
springen darf nicht bei jedem Sprung `git status` bedeuten.

Die Drossel merkt sich **nur den Zeitpunkt, an dem sie ausgelöst hat**, nicht die
abgelehnten Versuche. Andernfalls könnte ständiges Alt-Tabben die Aktualisierung
beliebig lange hinausschieben. Sie rechnet außerdem mit `time.monotonic`, denn
eine Wanduhr, die zurückspringt (Laptop aus dem Ruhezustand, Zeitabgleich),
würde jede Aktualisierung blockieren, bis sie wieder aufgeholt hat.

**Projektwechsel** (`_activate`). Die Panels wurden schon vorher neu gelesen; neu
ist der Scan, der Badges und Serverstand nachzieht. Der ist um 300 ms verzögert,
denn mit den Pfeiltasten durch die Liste zu wandern würde sonst für jedes Projekt
auf dem Weg einen Scan starten. Ein Timer, der bei jedem Wechsel neu anläuft,
lässt am Ende nur das Projekt übrig, auf dem man stehen bleibt.

**Ein abgelehnter Scan wird nachgeholt.** `ScanCoordinator.start()` weist einen
Stapel ab, solange ein anderer läuft, und gab das vorher an niemanden zurück.
`_start_scan()` meldet das jetzt, `_scan_current()` merkt sich den Schlüssel, und
`_on_scan_batch_finished()` holt ihn nach. Ohne das verlöre genau der Wechsel
während eines laufenden Durchlaufs seine Aktualisierung, also der Fall, in dem
man am ehesten wartet.

**GitHub bleibt außen vor.** Netzanfragen gegen ein Limit, für Daten, die sich in
Minuten statt Sekunden ändern, und das Panel hat einen eigenen Knopf.

**Beim Schließen wird nichts Neues mehr angefangen.** `closeEvent` setzt
`_closing`, hält den Verzögerungs-Timer an und verwirft einen vorgemerkten Scan.
Ohne das konnte nach dem `_scans.wait()` noch ein Stapel starten, etwa weil der
Timer gerade ablief oder weil `_on_scan_batch_finished` einen vorgemerkten Scan
nachholte. Qt bricht den Prozess ab, wenn ein Thread seinen Pool überlebt
(`QThread: Destroyed while thread is still running`), und genau das passierte
sporadisch beim Beenden, seit auf Fokus und auf jeden Projektwechsel gescannt
wird.

### Einzelne Blöcke committen

Drei Teile tragen das, und jeder kann für sich schiefgehen, ohne dass man es
sieht. Deshalb liest `tests/test_hunk_selection.py` das Ergebnis aus Git zurück
statt aus Branchly.

**Die Identität eines Blocks.** `DiffHunk.key` sind die vier Zeilennummern, nicht
die Position in der Liste. Eine Auswahl muss überleben, dass der Diff neu gelesen
wird (bei jedem Fokuswechsel passiert das), und sie muss aufhören zu gelten,
sobald sich die Datei darunter bewegt hat. Ein Schlüssel aus den Nummern leistet
beides von allein: eine geänderte Datei erzeugt andere, und die alten Einträge
passen nie wieder.

**Ein Patch, nicht mehrere.** `stage.build_patch()` schreibt alle gewählten
Blöcke in **einen** Patch. Die Zeilennummern jedes Blocks sind gegen dasselbe
Original gezählt, also träfe bei einem Patch pro Block jeder folgende auf eine
Datei, die der vorige schon verschoben hat. Git löst das, indem es den Kontext
sucht, und trifft meistens richtig. „Meistens" ist keine brauchbare Eigenschaft
für das, was den Inhalt eines Commits bestimmt.

**Der Commit-Weg.** `_do_commit()` setzt den Index wie bisher zuerst zurück,
genau dafür: der Patch wird gegen den letzten gespeicherten Stand angelegt.
Dateien ohne Blockauswahl gehen weiterhin ganz über `stage_files()`, die anderen
über `stage_selected_hunks()`. Danach wird die Auswahl vergessen, denn ihre
Schlüssel zählen gegen einen Stand, der jetzt Geschichte ist.

**Der halbe Haken.** `checked_paths()` zählt `PartiallyChecked` als dabei. Täte es
das nicht, fielen genau die Blöcke still unter den Tisch, die jemand ausgewählt
hat. Ein Klick auf den Haken selbst wirft die Blockauswahl weg
(`partial_cleared`), sonst sagte die Anzeige etwas anderes als der Commit tut.

Die Häkchen sind Links im gerenderten Dokument, weil in Rich Text kein Widget
Platz hat. `QTextBrowser.anchorClicked` meldet den Klick, das Schema
`branchly-hunk:` unterscheidet sie von einer echten Adresse.

### Anmelden: Device Flow statt Redirect

Von den OAuth-Varianten passt genau eine zu einem Desktop-Programm. Ein
Client Secret kann es nicht geheim halten, jeder kann es aus den Dateien lesen.
Eine Redirect-URL kann es nicht besitzen, es gibt keinen Webserver, und ein
lokaler wäre ein eigenes Problem. Der Device Flow braucht beides nicht: GitHub
gibt einen kurzen Code aus, der Nutzer tippt ihn in seinem eigenen Browser ein,
und das Programm fragt so lange nach, bis GitHub zustimmt.

`github_api/oauth.py` führt das Gespräch. Die vier Antworten, die nicht „hier ist
dein Token" lauten, bedeuten alle etwas anderes, und jede davon falsch zu
behandeln bricht den Ablauf auf eine eigene Art:

| Antwort | Bedeutung | Falsche Reaktion |
| --- | --- | --- |
| `authorization_pending` | Der Nutzer tippt noch | Aufgeben, während er tippt |
| `slow_down` | Zu oft gefragt, neues Intervall beachten | Weiterfragen, bis GitHub ganz abweist |
| `access_denied` | Im Browser abgelehnt | Ewig auf etwas warten, das nie kommt |
| `expired_token` | Code abgelaufen | Dasselbe |

Eine fehlgeschlagene HTTP-Anfrage mittendrin ist bewusst `pending` und kein
Fehler: ein verlorenes Paket ist keine abgelehnte Anmeldung. Die Gesamtfrist
beendet das Warten, wenn das Netz wegbleibt.

`interval` und `expires_in` kommen vom Server und werden als Schlafdauer und als
Frist benutzt. Eine Null oder ein Wort darin würde drehen oder nie enden, also
geht beides durch `_positive()`.

**Die Client-ID ist kein Geheimnis.** Genau dafür gibt es den Device Flow. Sie
steht trotzdem leer in `constants.py`, denn sie benennt eine konkrete
registrierte App. `BRANCHLY_GITHUB_CLIENT_ID` überschreibt sie, ohne dass Code
angefasst werden muss. Ist keine gesetzt, meldet `is_configured()` das und der
Dialog bietet nur den Token-Weg an, der nichts braucht.

Eine App eintragen, einmalig:

1. github.com → Settings → Developer settings → OAuth Apps → **New OAuth App**
2. Name frei wählbar, Homepage-URL beliebig, Callback-URL beliebig (der Device
   Flow benutzt keine)
3. Nach dem Anlegen **Enable Device Flow** ankreuzen, sonst weist GitHub die
   Anfrage mit `device_flow_disabled` ab
4. Die Client-ID in `GITHUB_OAUTH_CLIENT_ID` eintragen oder als
   `BRANCHLY_GITHUB_CLIENT_ID` in die Umgebung legen

Ein Client Secret wird nicht gebraucht und darf hier auch nicht hin.

**Gespeichert wird nur, was nachweislich funktioniert.** Beide Wege laufen durch
`viewer()`, bevor `token_store.save()` überhaupt gefragt wird. Ein Programm, das
angemeldet aussieht und bei der ersten echten Aktion scheitert, ist schlimmer als
eines, das die Anmeldung ablehnt.

### Der Änderungsbalken

`ui/change_map.py` zeichnet die ganze Datei als eine 20 Pixel breite Spalte und
markiert jede Stelle mit einer Änderung. Ein Klick springt dorthin. Das ist die
Idee der Scrollleiste, nur über den Inhalt statt über den Ausschnitt, weshalb er
neben ihr sitzt und nicht an ihrer Stelle.

**Eine Sprungmarke pro Änderungslauf, nicht pro Block.** Genau daran ist die
erste Fassung gescheitert: Zeigt man die ganze Datei, liefert Git **einen**
einzigen Block, und Marken pro Block zeigten alle auf den Dateianfang. Der
Balken sah richtig aus und tat nichts.

**Renderer und Balken müssen sich einig sein.** Beide laufen über denselben Diff
und nummerieren die Läufe geänderter Zeilen, einer um die Sprungmarke zu setzen,
einer um die Markierung zu zeichnen. Driften die beiden Läufe auseinander, zeigt
jede Markierung woandershin, und nichts daran sieht falsch aus. Deshalb teilen
sie sich `_row_changed()`, und `tests/test_change_map.py` vergleicht, was beide
erzeugen: jede Sprungmarke aus `change_spans()` muss im gerenderten Dokument
vorkommen, auf beiden Seiten und einspaltig.

Gezeichnet wird mit den kräftigen Statusfarben, nicht mit den Diff-Hintergründen.
Ein Hintergrund soll hinter Text zurücktreten; eine zwei Pixel hohe Marke in
einer grauen Spalte muss auf einen Blick auffallen. Jede Marke ist mindestens
drei Pixel hoch, sonst wäre der Balken genau dort leer, wo es darauf ankommt.

Ein Klick nimmt die **nächstgelegene** Marke, nicht nur einen Treffer. Eine
einzelne geänderte Zeile in einer langen Datei ist ein paar Pixel hoch, und
darauf zielen zu müssen hieße, doch wieder die Scrollleiste zu benutzen.

### Mehr Kontext in der Gegenüberstellung

Die zusätzlichen Zeilen sind keine Darstellungsfrage, sie stehen schlicht nicht
in dem Diff, den Branchly schon hat. `--unified=20` statt `--unified=3` heißt
also: Git erneut fragen. Deshalb hängt der Schalter an `reload_requested` und
nicht an `_rerender()` wie die Wort-Hervorhebung.

Gezeichnet wird über einen zweiten Token, `diff_context_quiet`. Bei drei Zeilen
Kontext ist der unveränderte Text ein Rahmen, bei zwanzig oben und unten ist er
der größte Teil der Fläche. In der normalen Farbe konkurriert er dann mit der
Änderung um die Aufmerksamkeit, also genau das Gegenteil des Zwecks.
`_context_colors()` tauscht dafür einen einzigen Token per
`dataclasses.replace()` aus, statt einen Schalter durch jede Renderfunktion zu
reichen.

### Anmeldung: `GIT_ASKPASS` statt eines gespeicherten Passworts

`GIT_TERMINAL_PROMPT=0` ist richtig, eine GUI hat kein Terminal. Der Preis ist,
dass ein Repository, für dessen Host der Credential Helper nichts kennt, sofort
scheitert:

```
fatal: could not read Username for 'https://github.com': ...
```

`error_key()` ordnet das `sync.auth_failed` zu, und der Nutzer las „Der Server
hat die Anmeldung nicht akzeptiert", obwohl nie eine geschickt wurde.

Branchly hat aber bereits ein GitHub-Token im Schlüsselspeicher, für das Panel.
`services/git_credentials.py` entscheidet, ob es hier zählt, `gitops/askpass.py`
baut die Umgebung, und `resources/branchly-askpass.py` ist das Programm, das Git
mit der Frage als Argument aufruft und dessen erste Ausgabezeile es als Antwort
nimmt.

**Warum die Umgebung und nicht die Kommandozeile.** Argumente eines Prozesses
kann jeder Benutzer der Maschine über `ps` lesen, die Umgebung nur der
Eigentümer. Ein `http.extraHeader` mit dem Token wäre der kürzere Weg und der
falsche.

**Warum so eng gefasst.** Nur `https`, nur `github.com` (exakter Hostvergleich,
sonst nähme `github.com.evil.invalid` das Token entgegen), nur wenn eines
gespeichert ist. Eine SSH-Adresse authentifiziert mit einem Schlüssel, jede
andere Adresse gehört jemand anderem.

**Nicht an `github_enabled` gekoppelt.** Der Schalter regelt Issues, Pull
Requests und Avatare. Wer ihn ausschaltet und das Token liegen lässt, erwartet
trotzdem, dass Senden funktioniert.

`SSH_ASKPASS` wird mitgesetzt, damit auch eine Passphrasen-Abfrage den Prozess
nicht hängen lässt: das Programm antwortet dann mit nichts und Git gibt sofort
auf.

Bewiesen wird das nicht am Code, sondern an einem echten HTTP-Server in
`tests/test_git_credentials.py`, der 401 schickt, die Anmeldung mitschreibt und
sie mit dem Erwarteten vergleicht. Dazu ein Test, dass das Token in keinem
Argument auftaucht.

### Der erste Push eines Branches

`git push --set-upstream origin` liest sich wie „sende diesen Branch und merk dir
wohin", und das ist es nicht. Mit dem voreingestellten `push.default = simple`
verweigert Git die Arbeit, denn ein Branch ohne Upstream liefert keine Refspec:

```
fatal: The current branch main has no upstream branch.
```

Der Branchname muss also auf die Kommandozeile, sobald ein Upstream gesetzt wird.
`gitops.remote.push()` holt ihn sich selbst über `current_branch()`, wenn der
Aufrufer keinen mitgibt, und verweigert bei losgelöstem HEAD mit einem eigenen
Marker statt mit Gits Ratgeberblock.

Umgekehrt wird der Name **nicht** mitgegeben, wenn bereits ein Upstream
eingetragen ist. Dann folgt Git der Tracking-Konfiguration, und die darf durchaus
auf einen Remote-Branch mit anderem Namen zeigen.

### Wieso das Fenster eine Mindestbreite hatte

Eine Reihe Knöpfe in einem `QHBoxLayout` meldet als Minimum die Summe ihrer
Breiten. Fünf Knöpfe in der Projektzeile, sechs Bedienelemente über der
Gegenüberstellung, dazu ein `QComboBox`, der so breit sein will wie sein längster
Eintrag: zusammen ergab das eine Mindestbreite von 1993 Pixeln, auf einem
1920er-Bildschirm also mehr als der ganze Schirm.

Das ist kein Schönheitsfehler. Der Fenstermanager liest `WM_NORMAL_HINTS`, sieht
ein Fenster, das nicht schmaler werden kann, und streicht
`_NET_WM_ACTION_MAXIMIZE_HORZ` und `_NET_WM_ACTION_MAXIMIZE_VERT` aus
`_NET_WM_ALLOWED_ACTIONS`. Der Maximieren-Knopf verschwindet aus der
Titelleiste, und zwar ohne dass irgendwo ein Fehler auftaucht.

Behoben über `FlowLayout` in den Kopfzeilen, Wortumbruch in den langen Labels und
`setMinimumContentsLength()` auf den Auswahlfeldern. `FlowLayout` brauchte dafür
zwei Korrekturen:

- **`sizeHint()` liefert jetzt die Breite einer einzigen Zeile**, nicht mehr das
  Minimum. Qt gibt einem Widget seinen Size-Hint und drückt erst bei Platzmangel
  Richtung Minimum. Ein Hint gleich dem Minimum stapelte die Knöpfe also auch
  dann übereinander, wenn reichlich Platz war.
- **`QRect.right()` ist das letzte Pixel, nicht das erste dahinter.** Die Zeile
  war dadurch ein Pixel zu schmal für ihren eigenen Hint, und das letzte Element
  brach um.

`tests/test_window_size_and_push.py` misst die Mindestbreite des echten Fensters
gegen 1024 Pixel, auf Deutsch und auf Englisch. Deutsch ist der schlimmere Fall,
jedes Label ist länger.

### Wenn ein Knopf nichts tun kann

Ein Qt-Stylesheet gewichtet wie CSS, und ein ID-Selektor wiegt schwerer als eine
Pseudoklasse. `QPushButton#Primary` schlug also `QPushButton:disabled`, und der
Commit-Knopf blieb in voller Akzentfarbe stehen, während `isEnabled()` längst
`False` war. Das sieht nicht nach „wartet auf eine Eingabe" aus, sondern nach
kaputt.

Jede Steuerung hat deshalb eine eigene `:disabled`-Regel, die ID-Varianten
ausdrücklich mit: `QPushButton#Primary`, `#Danger`, `#Link`, dazu `QToolButton`,
die Eingabefelder, `QCheckBox`, `QRadioButton`, `QLabel`, `QTabBar::tab` und die
Menüeinträge. Die Farben kommen aus drei eigenen Token, `disabled_bg`,
`disabled_text` und `disabled_border`. `disabled_text` ist dunkler als
`text_muted`, denn gedämpfter Text soll noch gelesen werden, ausgegrauter soll
übersprungen werden.

Geprüft wird das gerendert, nicht gelesen: `tests/test_theme.py` zeichnet jede
Steuerung ein- und ausgeschaltet und zählt die abweichenden Pixel. Eine Regel,
die von einer anderen überstimmt wird, steht sonst im Stylesheet und wirkt
trotzdem nicht.

### Erscheinungsbild im Menü statt im Dialog

Hell und Dunkel liegen als abhakbare `QAction` in einer exklusiven
`QActionGroup` unter *Ansicht → Erscheinungsbild*. `_choose_theme()` schreibt die
Einstellung sofort weg und ruft `_apply_theme()`, das Stylesheet,
`refresh_theme_aware()`, Sidebar, Graph und Gegenüberstellung nachzieht.

Der Einstellungsdialog kennt das Feld nicht mehr und gibt `theme` unverändert aus
`self._original` zurück. Ohne das würde ein Besuch im Dialog die Wahl aus dem
Menü mit dem Stand überschreiben, den der Dialog beim Öffnen gesehen hat.

### Handbücher bauen

`scripts/build_manuals.py` erzeugt jedes Bild in jeder Sprache und prüft danach,
ob die Handbücher noch dazu passen. Zum Aufrufen:

```
scripts/build_manuals.py                 alles
scripts/build_manuals.py --language de   eine Sprache
scripts/build_manuals.py --check         nur prüfen, nichts erzeugen
```

Screenshots verrotten leise: nichts stürzt ab, kein Test wird rot, das Handbuch
beschreibt nur irgendwann ein Programm, das es nicht mehr gibt. Die einzige
Gegenwehr ist, das Erneuern billig zu machen, und die Arten des Auseinanderdriftens
für einen Test sichtbar:

- Ein Bild, auf das gezeigt wird und das es nicht gibt.
- Ein Bild, das erzeugt und nie benutzt wird. Das heißt, eine Funktion wurde
  fotografiert und nie beschrieben.
- Ein Bild aus der falschen Sprache.
- Abschnitte, die es in einer Sprache gibt und in der anderen nicht.
- Eine Sprache ohne Handbuch.

`tests/test_manuals.py` hält die Prüfungen fest. Die Prüfungen selbst stehen im
Skript, weil man sie beim Schreiben von Hand laufen lassen können muss.

Der Demo-Datensatz ist erfunden: `Alex Berg`, `example-team`, Projekte wie
`invoicing` und `sitemap`, Kategorien in der Sprache des Bildes. Ein Handbuch mit
den echten Projekten seines Autors ist kein Handbuch, sondern ein Blick in
dessen Rechner.

### Zurücksetzen

Die einzige Operation, die nichts rückgängig machen kann. Ein Commit liegt im
Reflog, ein gelöschter Branch auch, eine verworfene Änderung nirgends. Deshalb
trennt `services/revert.py` zwei Fälle, die in einer gemeinsamen Zählung
untergehen würden:

- **`ACTION_RESTORE`**: getrackte Datei, es gibt einen committeten Stand.
- **`ACTION_DELETE`**: ungetrackte Datei, es gibt keinen. Ebenso eine nur
  vorgemerkte neue Datei, denn sie aus dem Commit zu nehmen hinterlässt exakt
  eine ungetrackte Datei, und die stehen zu lassen wäre nach „alles
  zurücksetzen" nicht erklärbar.

`restore_committed()` setzt `--source=HEAD --staged --worktree`, also beide
Seiten. Nur den Arbeitsbaum zurückzusetzen ließe eine vorgemerkte Änderung
stehen, und die Datei stünde unmittelbar danach wieder in der Liste, die der
Nutzer gerade geleert hat.

Der Plan wird im Fenster aus `read_state()` neu gelesen, nicht aus dem, was auf
dem Schirm steht. Die Liste, der jemand zustimmt, muss der Stand von jetzt sein.

### Ein Projekt mit einem Server verbinden

`services/remote_link.py` beantwortet die Frage, die vor dem Schreiben steht, und
`ls_remote_url()` macht sie überhaupt beantwortbar: `ls-remote` gegen eine
**Adresse** statt gegen einen konfigurierten Remote. Ob eine Adresse taugt, muss
feststehen, bevor sie in der Konfiguration landet, sonst ist der einzige Weg zur
Antwort, sie einzutragen und zu sehen, was kaputtgeht.

Die Funktion unterscheidet drei Antworten, und alle drei bedeuten etwas anderes:
eine Liste von Branches, eine leere Liste (Repository existiert, ist aber leer)
und `None` (nicht erreichbar). Zusammengefasst wären sie unbrauchbar.

Der entscheidende Punkt ist `collides`: Historie auf dem Server **und** hier. Das
Verbinden überschreibt nichts, es schreibt eine Zeile. Das nächste Senden wird
aber abgelehnt, und der übliche Ausweg wirft eine der beiden Historien weg. Nur
in diesem Fall bekommt der Nutzer eine Auswahl, und voreingestellt ist die
folgenlose.

Der Vorschlag kommt aus der Nachbarschaft: welchem Besitzer die übrigen Projekte
auf diesem Rechner gehören, ist mit großer Wahrscheinlichkeit auch der Besitzer
dieses einen. Das schlägt eine Nachfrage beim Server, die Token und Netz
braucht, und es rät nie auf ein fremdes Konto: ohne Anhaltspunkt bleibt das Feld
leer.

### Eintrag im Anwendungsmenü

`install_dependencies.install_desktop_entry()` schreibt nach einer erfolgreichen
Installation `~/.local/share/applications/branchly.desktop` und kopiert das Icon
nach `~/.local/share/icons/hicolor/256x256/apps/`. Nur unter Linux, nur in die
Verzeichnisse des Benutzers: systemweit bräuchte es Root für etwas, das niemanden
sonst angeht.

Die `Exec`-Zeile wird dabei auf den absoluten Pfad dieser Installation
umgeschrieben. Die ausgelieferte Datei ermittelt ihren Ort über `%k` selbst, und
das füllt jede Desktop-Umgebung aus, außer denen, die es nicht tun. Ein Starter,
der auf jedem fünften Desktop stillschweigend nichts tut, ist schlimmer als eine
längere Zeile.

`StartupWMClass` muss die **Klasse** aus `WM_CLASS` treffen, also `Branchly` und
nicht `branchly`. Sonst ordnet die Taskleiste das Fenster dem Starter nicht zu
und zeigt zwei Einträge für dasselbe Programm.

### Single-file executable (frozen mode)

`build-exe.py` builds a PyInstaller one-file executable for the system it runs
on. It writes `VERSION` from the history, sets up a build venv in `build/exe/`
without the system's packages, stages the read-only files, writes a spec file
and checks the result with `--version`. Inside the executable `paths.IS_FROZEN`
is set, and a few things work differently:

- **Read-only files as data.** `VERSION`, `locales/`, `resources/` and the
  manuals with their screenshots are staged in the layout of a checkout and
  unpacked to `sys._MEIPASS`. `paths.project_root()` returns that directory,
  so every path built on it stays the same. Nothing is ever written there: the
  directory is deleted when the program ends.
- **Version from the file only.** `version._resolve` reads the bundled
  `VERSION` and never runs git or rewrites the file. `--version` prints the
  full label before any Qt module is imported, which is what the build's smoke
  test needs on a runner without a display.
- **No venv, no installer.** `sys.executable` is the program itself; running it
  with `-m venv` or a script path would start another Branchly. The re-exec into
  `.venv` is skipped, a missing package is reported as a broken build instead of
  opening the installer, `run_install` and `launch_installer_subprocess` refuse,
  and Settings → General shows *Repair dependencies* greyed out with a note.
  tkinter and `installer_ui` are left out of the build.
- **The executable is its own askpass helper.** There is no Python to run
  `resources/branchly-askpass.py` with, so `GIT_ASKPASS` names the executable
  and `BRANCHLY_ASKPASS_HELPER=1` is set for git only. `run.py` checks it right
  after its first imports and runs the bundled script through `runpy`, so the
  protocol is the same file in both forms. Each prompt unpacks the executable
  once more, which costs a moment.
- **Child processes get the system's libraries.** PyInstaller points
  `LD_LIBRARY_PATH` at the unpacked files, and its Qt hooks add more variables.
  Inherited, they would make git, ssh or the file manager load Branchly's
  libraries. `paths.use_system_environment_for_children()` wraps
  `subprocess.Popen` once at startup (`run.start_frozen`), and
  `runner.build_environment` and `updater.restart` start from
  `paths.child_environment()`: every entry pointing into `sys._MEIPASS` is
  dropped, and `LD_LIBRARY_PATH` gets its original value back.
- **Manual.** `_open_manual` copies the manual and its screenshots into the
  cache directory before handing it to the desktop, because the unpacked copy
  disappears with the program.
- **Menu entry.** On the first start under Linux, `start_frozen` writes the same
  `branchly.desktop` the installer writes, with `Exec` naming the executable;
  the icon goes to `~/.local/share/icons` as before.
- **Updates from releases.** `updater.check`/`apply` read `releases/latest`
  instead of the branch head. They compare the build number in the tag
  `v<version>-build<build>` with `APP_BUILD`, list the commits in between
  through `/compare` from the commit in `VERSION` to the release's
  `target_commitish`, and download the asset `paths.executable_name(version,
  build)` next to the running file. The name carries the version, so nothing is
  overwritten, and Windows would refuse to overwrite a running `.exe` anyway.
  The old path is kept in `update.json` in the configuration directory, not in
  `settings.json`, which the window writes back when it closes.
  `finish_executable_update()` in the new program points a menu entry that
  named the old file at itself and deletes the old file; while the old file is
  still running, the deletion waits for the next start, and a file never
  deletes itself. `restart()` starts the new file with
  `PYINSTALLER_RESET_ENVIRONMENT=1`, so it unpacks itself afresh.

`.github/workflows/release-exe.yml` runs the same script on Ubuntu 22.04 (the
oldest glibc) and Windows on every push to `main`, with the full history,
because every commit is a new build number. It then publishes the release.

## Versionsnummer

Die Nummer wird aus der Commit-Historie abgeleitet und von niemandem hochgezählt,
nach demselben Verfahren wie in servicereports und pmtool (`version.py`):

| Stelle | Bedeutung |
|---|---|
| major | Von Hand gesetzt, derzeit `0`. Nur für ein Release, das es wirklich rechtfertigt |
| minor | Commits, in denen Branchly ein Fenster dazubekam: eine neue `ui/*_dialog.py` |
| patch | Commits seitdem |
| build | Alle Commits |

`0.8.4 (26)` heißt also: der 26. Commit, das achte Fenster, vier Änderungen
seitdem. Im About-Fenster stehen dazu der Kurz-Hash und das Datum des letzten
Commits, sodass sich eine Nummer aus einem Fehlerbericht einem Commit zuordnen
lässt.

Ein Fenster ist die Schwelle, weil es eine vertretbare ist: etwas Neues, das man
öffnen kann. Commits zu zählen, deren Titel mit „Add" anfängt, läuft davon, weil
„Add" für ein korrigiertes Label genauso fällt wie für eine neue Funktion. Mehrere
Fenster in einem Commit zählen einmal, das Bearbeiten eines vorhandenen gar nicht.

Drei Quellen, in dieser Reihenfolge:

| Quelle | Wann |
|---|---|
| `BRANCHLY_VERSION` | Fester Wert, für Tests und einmalige Läufe |
| Git-Historie | Jeder Checkout |
| Datei `VERSION` | Eine Installation ohne `.git` |

`VERSION` ist nicht eingecheckt, denn eine eingecheckte Kopie wäre einen Commit
später schon veraltet. Geschrieben wird sie vom Hook `.githooks/post-commit`
nach jedem Commit und außerdem immer dann, wenn Branchly die Historie liest. Ein
Zeitstempel aus `.git/logs/HEAD` und `.git/index` merkt, ob sich die Historie
bewegt hat, sodass ein unveränderter Checkout beim Start ohne einen einzigen
Git-Aufruf antwortet.

Den Hook aktiviert man einmal pro Checkout:

```
git config core.hooksPath .githooks
```

Der Installer erledigt das für einen Checkout selbst, lässt aber einen schon
gesetzten anderen `core.hooksPath` in Ruhe: wer den gesetzt hat, hatte einen
Grund, und ihn zu überschreiben schaltete dessen Hooks still ab.

Ein Update über das ZIP-Archiv bringt keine Historie mit. Die alte `VERSION`
wird dabei entfernt, weil sie sonst eine Version behauptet, die die
Installation nicht mehr ist. Es gibt bewusst keinen erfundenen Ersatz wie
`0.0.0`: eine unbekannte Version heißt `unknown`.

`version.py` ruft Git selbst auf, statt über `gitops` zu gehen, das sonst die
einzige Stelle dafür ist. Der Grund ist ein Importzyklus: `constants` braucht die
Version, und `gitops` braucht `constants`. Die Befehle sind fest, lesen nur und
zeigen ausschließlich auf Branchlys eigenen Ordner.

## Themes und Sprachen erweitern

**Theme:** In `config/theme.py` eine `ThemeColors`-Instanz anlegen und in `_THEMES`
eintragen. Kein Widget kennt Hex-Werte; `tests/test_theme.py` prüft, dass jedes
Theme jeden Token definiert, dass jeder Wert eine Farbe ist und dass jede
Steuerung im ausgeschalteten Zustand anders aussieht als im eingeschalteten.

**Sprache:** Eine JSON-Datei in `locales/` ablegen. Englisch ist der Fallback für
fehlende Schlüssel, `_label` liefert den Namen in der Auswahl.
`tests/test_i18n.py` erzwingt, dass DE und EN identische Schlüssel **und**
identische Platzhalter haben. Das ist die Bremse gegen Auseinanderdriften.

## Tests

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v
```

`tests/support.py` baut Wegwerf-Repos mit eigenem `HOME` und eigener
`GIT_CONFIG_GLOBAL`, damit die Suite auf einer Entwicklermaschine mit reicher
`~/.gitconfig` genauso läuft wie auf einem nackten CI-Runner. `temp_repo_pair()`
liefert zwei Clones eines Bare-Repos, die Form, die jeder Sync- und Konflikttest
braucht.

`tests/support_github.py` startet einen echten HTTP-Server auf localhost als
Ersatz für api.github.com, statt `requests.Session` zu stubben. Genau die Stellen,
die eine Attrappe verdecken würde, sind die interessanten: dem `Link`-Header
folgen, ein 304 richtig deuten, Rate-Limit-Header lesen, aus einem 422 einen Satz
machen. Das GitHub-Panel wird gegen denselben Server gefahren, damit der ganze
Weg geprüft ist: ein Klick wird zum Request, die Antwort wird zu Zeilen, und auf
einen Schreibzugriff folgt ein Nachladen, das nicht aus dem Cache kommen kann.

Ein Detail, das man einmal falsch macht: das Panel meldet Fehler in einem modalen
Dialog. Im Test würde dessen `exec()` auf einen Klick warten, der nie kommt, also
ersetzt `tests/test_github_ui.py` die `QMessageBox` durch eine, die nur
mitschreibt.

Die Tests der Sicherheitsschicht laufen in der CI **zuerst**, in einem eigenen
Schritt. Fällt dort etwas um, ist der Rest nicht mehr interessant.

## Linting

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/ruff check .
```

Die Regeln stehen in `ruff.toml` und sind danach ausgewählt, was der Code ohnehin
tut, nicht um einen neuen Stil durchzusetzen. Maßstab waren die vorhandenen
`# noqa:`-Kommentare: sie nennen `SLF001`, `ANN`, `BLE001`, `N802` und die
Bandit-Codes, und ein solcher Kommentar bedeutet nur etwas, wenn die Regel auch
eingeschaltet ist.

Zwei Entscheidungen, die man sonst nachschlagen müsste:

- **`S105`, `S106` und `S107` sind global aus.** Sie greifen auf den *Namen* einer
  Variablen, also auch auf `ERROR_NO_TOKEN` und auf eine Themefarbe namens
  `check_pass`. Branchly legt per Entwurf kein Geheimnis in eine Datei, das Token
  liegt im Schlüsselspeicher. Jeder Treffer wäre ein Name, kein Geheimnis.
- **`SLF001` ist in `tests/` aus.** Ein Panel-Test, der nicht in die Liste des
  Panels schauen darf, ist kein Test. Vorher standen 134 Marker „das ist
  Absicht" im Testcode, was den Marker bedeutungslos machte.

ruff ist ein Entwicklungswerkzeug und steht deshalb in `requirements-dev.txt`,
nicht in `requirements.txt`: wer Branchly installiert, soll keinen Linter
mitinstallieren. Die CI lintet vor den Tests.

## Plattformen

Getestet unter Linux. Alle OS-Spezifika liegen hinter `paths.py` (Konfig- und
Cache-Verzeichnisse, venv-Interpreter) und `services/open_with.py` (`xdg-open`,
`os.startfile`, `open`). Die CI-Matrix deckt Ubuntu 22.04, 24.04 und
`windows-latest` mit Python 3.11 und 3.12 ab.

# webmenue4ha - WebMenü Schulverpflegung für Home Assistant (nur lesend)

Installation: Ordner `custom_components/webmenue4ha` nach `<HA-config>/custom_components/` kopieren oder github-Link einfügen
Home Assistant neu starten, dann *Einstellungen -> Geräte & Dienste -> Integration hinzufügen -> WebMenü4HA*.
Pro Kind einen eigenen Eintrag anlegen (eigener Login). Einrichtung in zwei Schritten: 1. Anmeldung, 2. Einstellungen.

Entitäten je Kind:
- Guthaben
- Essen heute
- Nächstes Essen
- Anzahl Bestellungen diese Woche
- nächste Bestellfrist offene Tage
- Bestellung fehlt (binary), ausgesondert die Ausnahmetage
- Kalender "Essen"

Optionen (Zahnrad am Eintrag):
- Anrufintervall 4/6/8 h
- im Voraus zu lesende Wochen (1-8, Standard 3),
- Wochentag-Ausnahmen
- Ausnahme-Tage (JJJJ-MM-TT, kommagetrennt),
- Zusatzstoffe in Klammern ausblenden
- Kalender-Kurztitel
- Namen im Eintragstitel maskieren
- Uhrzeit und Dauer der Mahlzeit im Kalender (leer = ganztägig)

Debug-Log: `logger: logs: custom_components.webmenue4ha: debug`. Namen und WebMenü-ID erscheinen nur
maskiert (erster und letzter Buchstabe), Passwort, Cookies und Viewstate nie.

Logs weitergeben: Die Integration maskiert Name und WebMenü-ID in ihren eigenen Logzeilen immer.
Home Assistant selbst schreibt aber den Titel des Eintrags und die Entitäts-IDs (enthalten den Namen) in eigene
Logzeilen. Vor dem Weitergeben von Logs daher die Option "Namen im Titel maskieren" aktivieren oder den Eintrag
und das Gerät umbenennen.

Adresse: nur der Teil bis zum Ende der Domain (z. B. https://schulverpflegung-xyz.webmenue.info); alles dahinter
wird abgeschnitten.
Nach dem Aktualisieren der Dateien Home Assistant komplett neu starten (nicht nur die
Integration neu laden), sonst bleiben alte Übersetzungen im Cache und im Dialog erscheinen Rohschlüssel.

Die Integration liest nur. Es gibt keinen Code, der bestellt, ändert oder storniert.

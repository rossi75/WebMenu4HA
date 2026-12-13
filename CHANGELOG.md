# Changelog

## 0.1.2 - 08.12.2026
- Neue Option für den Kalender: Uhrzeit der Mahlzeit (HH:MM, optional) und Dauer in Minuten (Standard 30). Ohne Uhrzeit bleibt es ein ganztägiger Termin.
- Der Kalendereintrag "aktuell/nächstes" blendet eine Mahlzeit aus, sobald ihre Zeit vorbei ist.

## 0.1.1 - 07.12.2026
- Adresse wird bereinigt: Pfad (z. B. /webmenue/login.aspx), Parameter und Benutzerinfo werden abgeschnitten, Host kleingeschrieben, immer https. Hinweis dazu im Eingabefeld.
- Login-Name wird von Leerzeichen befreit, das Passwort wird nie verändert. Leere Eingaben lösen keinen Login-Versuch aus.
- Zugangsdaten werden nur an echte WebMenü-Loginseiten gesendet (sonst Fehler "kein WebMenü-Portal").
- Formulare werden im Zeichensatz der Portalseite (ISO-8859-15) gesendet, wie ein Browser es tut (Umlaute/€ im Passwort).
- Standard "Namen im Titel maskieren" ist jetzt aus. Hinweis zum Teilen von Logs ergänzt.
- Einstellungen im Einrichtdialog (Schritt 2) und im Optionsdialog.

## 0.1.0 - 07.12.2026
- Erste Version: Guthaben, Essen heute/nächstes, Bestellungen der Woche, "Bestellung fehlt", Kalender, Optionen, Icon, maskierte Debug-Logs.

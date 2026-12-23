# Prüfstand · synthetische Community-Testfassung
Python-Standardbibliothek, isolierter Testordner ohne Netzwerk. 17/17 automatisierte Tests erfolgreich.
- Exakte Decimal-Betragsnormalisierung, verschiedene Minor-Unit-Währungen, Vorzeichen-Umkehr, Format-/Präzisionsfehler, keine Währungs-Gesamtsumme.
- Reproduzierbare Monats-/Kategorie-/Rohsummen, unveränderte Originalkategorie, local overrides/gleichrangige Regelkonflikte, Mehrfach-Bank-ID und Fingerprint (keine stille Löschung), unklare gleichartige Buchungsschlüssel, leere Kategorien, unbekannter Status, beschädigte CSV-Zeilen, falsche Kopfzeile und abgebrochene CSV-Quelle.
- Vormerkungen ausgeschlossen, Erstattungen unabhängig von laufenden Einnahmen, Anlagen/Darlehenshauptforderung/Sondertilgung/Zinsen getrennt.
- Explizite eigene Gegenbuchung plus genaue Kartenpaare einschließlich selbst referenzierter Einzelposten/Erstattungssumme; fehlende Einzelbuchung, ungleiche Währung, mehrgliedrige Gruppe oder Zeitfenster blockieren Abgleich. Ungeklärtes und vormerkte Zeilen sichtbar. Prüfbezug auf gewöhnlicher Ausgabe blockiert.
- CLI-Ausgabepfad exklusiv (verweigert Überschreibung), Eingabe-Bytes unverändert; POSIX-Dateiberechtigung 600.
Keine Prüfung an echten Exporten, realen Konten oder Drittsoftware. Kein Nachweis einer Steuer-/Buchhaltungstauglichkeit. Konkrete Spalten und tatsächliche Vorzeichen-/Währungs-/Referenzkonventionen müssen Nutzer lokal verifizieren.

# Woher die Emulatoren ihre Software beziehen

Stand 24. Dezember 2026. Untersucht wurden öffentliche Projektangaben und
lokale Quelltextauszüge. Es wurden weder BMW-Dateien aus fremden Repositories
geladen noch Programme der untersuchten Projekte ausgeführt.

## Drei unterschiedliche Eingabeformen

| Projekt | Was der Benutzer bereitstellt | Was das belegt |
|---|---|---|
| [IDEmu](https://github.com/herrbimmer/IDEmu) | Eigene PSdZData- oder SWFL-Pakete | Der Assistent sucht lokale Pakete. Die Releases enthalten laut Projekt keine BMW-Daten. |
| [IDEmuEx](https://github.com/wizardengineer/IDEmuEx) | Eigene SWFL-Dateien | Fork mit demselben Grundprinzip. Kein unabhängiger Beschaffungsweg. |
| [NBTFoundry](https://github.com/NBTFoundry/simulator) für NBT und EntryNav2 | PSdZData mit dem Verzeichnis swe/ | Die originale Oberfläche wird aus Programmierdaten zusammengestellt. |
| NBTFoundry für NBT EVO | Kopien der Verzeichnisse /opt und /etc | Die Anleitung nennt den nötigen Dateibestand. Seine Herkunft bleibt offen. |
| [BMW-NBT-Emulator](https://github.com/DAviS0d/BMW-NBT-Emulator#firmware) | Vorbereitete IFS-Dateien und Shader-Daten | Die Dokumentation verweist auch auf Git LFS. Das beschreibt die Bereitstellung im Projekt und belegt keinen Auslesevorgang am Auto. |

Der [IDEmu-Builder](https://github.com/herrbimmer/IDEmu/blob/b6bb8087b423184a814d82c1344d4a5c8d931310/idemu/builder.py#L205-L229)
prüft beim untersuchten QNX-Ziel, ob die schreibgeschützten HMI-Daten
vorliegen. Er erstellt dafür ein eigenes virtuelles Laufwerk. Das erklärt,
warum eine authentische Oberfläche auch ohne komplettes Speicherabbild
möglich ist. Die Paketaufteilung gilt nur für das untersuchte Ziel.

## Offizielle Quelle und offene Frage

[BMW North America, Installationshinweise S. 2 und 6](https://bmwtechinfo.bmwgroup.com/tisUI/assets/site_information.pdf#page=6)
beschreibt ISTA-Client und Programmierdaten als getrennte Installationen.
[Das europäische AOS-Portal](https://aos.bmwgroup.com/technical-requirements)
dokumentiert technische Voraussetzungen. Keine der geprüften Quellen
bestätigt den Abruf eines beliebigen historischen Datenstands für private
Offline-Emulation. Die Herkunft der persönlichen Datenbestände der Autoren
ist ebenfalls nicht belegt.

## Entscheidung für den F20

Die [16 fotografierten SWFL-Versionen](hardware.md#diagnostic-baseline-for-local-catalog-comparison)
bilden den Suchschlüssel. Die [Diskussionen zu EntryNav1](https://github.com/JayJay3071/nbt-android-auto/issues/90)
und [weiteren Varianten](https://github.com/JayJay3071/nbt-android-auto/issues/68)
liefern keine verifizierte Dateiliste für diese Kombination.
Die ID 00002466 kommt als Abhängigkeit vor. Daraus folgt keine HMI-Rolle.

Vor einem Kauf zuerst die Verfügbarkeit einer Paketliste für die exakten
Versionen prüfen. Dann nach einer Zuordnung der Anwendung und der Dateien
unter /optmmc/hmi/ sowie /opt/hmi/data/ro/ fragen. Eine Liste der enthaltenen
Dateipfade je Paket reicht für den [ersten Abgleich](resources.md).
Eine Bestätigung des Dateinamens allein belegt weder die Grafikformate noch
die Erlaubnis zur Weitergabe. Bei abweichenden Versionen den Befund als
Vergleich und nicht als Treffer behandeln.

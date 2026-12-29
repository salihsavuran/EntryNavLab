# HMI-/Runtime-Beschaffungsmatrix (Phase 3)

Stand: 2026-12-25. Die maschinenlesbare Fassung steht in
[`knowledge/hmi-acquisition-matrix.json`](../knowledge/hmi-acquisition-matrix.json)
und [`knowledge/dependency-matrix.json`](../knowledge/dependency-matrix.json);
automatisch erzeugte Tabellen stehen in [`knowledge/tables.md`](../knowledge/tables.md).

## Grundsatz

Es wurden keine fremden proprietären Firmware-Dateien heruntergeladen,
extrahiert oder ausgeführt. Öffentliche Repositories liefern überwiegend
Dokumentation, Identifikatoren, Extraktionsstatistiken und Quellcode; die
originalen BMW-/NVIDIA-Binaries bleiben lizenzpflichtig. Beschaffung über
Fahrzeugkommunikation, Flashen, Umgehen von Signaturen oder Mirrors ist
ausgeschlossen (`SECURITY.md`). Die Matrix bewertet daher **rechtmäßige
Bezugswege, Verfügbarkeit und Kompatibilitätsrisiken**, keine Umgehungen.

## Wie andere Forscher Firmwarekomponenten erhielten (öffentlich dokumentiert)

| Quelle | Dokumentierter Weg | Veröffentlichung der Dateien? | Belastbarkeit / Grenze |
|---|---|---|---|
| `mahmoodali-01/entrynav1-carplay` (MIT, `b635db68`) | Eigene F48-SVT/IDs, dann Offline-Auswertung ausgewählter SWFL-Dateien aus **PSdZData 4.55.11 Full**; LZMA-/UBI-/ELF-Prüfung im Speicher, keine Fahrzeugausführung. | Nein. Nur Docs/Statistik; Originale in privater Ablage (`private/firmware-45511/`) des Projekts. | REPORTED; Fremdversion 130.026.001, keine Ziel-HWEL. |
| `XanderSDK33/bmw-entrynav1--entrynav-reverse-engineering` | Eigener F31 (10/2015) über OEM-ENET/OBD read-only plus Bench-Tear-down; volle PSdZData „sourcing separately, not from mirrors“. | Nein; README nennt IDs/Messungen, keine Firmware-Dateien. | REPORTED; widersprüchliche SoC-/Speicher-/UART-Angaben. |
| `SimonRenggli1/entrynav1-carplay` | F30-Issue 1 nennt HWEL/BTLD/SWFL/CAFD; Issue 2 berichtet 130.026.001-ELF-/QEMU-/Mesa-Arbeit an HmiMain3D und ein separates HU_ENTRY(Windows-CE)-Projekt. | Keine proprietären Dateien im öffentlichen Repo beschrieben. | REPORTED; QEMU/Mesa-Arbeit ist Work-in-Progress. |
| `IDEmu`, `IDEmuEx`, `NBTFoundry`, `BMW-NBT-Emulator` | Nutzer liefern eigene PSdZData-/SWFL-Pakete bzw. lokale Kopien; Releases enthalten laut Projektangaben keine BMW-Daten. | Nein bzw. nur eigene vorbereitete Daten/Anleitungen. | Nur Konzept-/Paketstruktur, kein EntryNav1-Originalersatz. |
| BMW-Updates `UPD07032/041/044/052` | Öffentliche BMW-Update-Dateien, offline gehasht/inventarisiert. | Nein (Firmware selbst ist proprietär); nur Metadaten/Hashes. | CONFIRMED; enthalten **keine** HMI-/Basisdateien. |
| Offizielle BMW-ISTA-/AOS-/Produktdokumentation | Trennung von ISTA-Client und Programmierdaten; lizenzpflichtiger Bezug über autorisierte Kanäle. | Nein. | Kein Nachweis eines frei verfügbaren historischen 110.005.011-Datensatzes. |
| GENIVI `gdp-hmi` u. ä. | Öffentliche Referenzimplementierung für LayerManager-/Fokuskonzepte. | Ja, Open Source (Lizenzen je Datei prüfen). | Keine Binär-/ABI-Kompatibilität mit der EntryNav1-Version belegt. |

## Priorisierte Matrix

| Prio | Komponente | Öffentlich berichteter Ort/Version | Kompatibilität zur Zielbasis (110.005.011 / HWEL 00002747-004.001.007) | Verfügbarkeit & Bezugsweg | Rechtliche Voraussetzungen | Verbleibende Unsicherheiten |
|---:|---|---|---|---|---|---|
| 1 | SWFL-zu-HMI-Zuordnung + Dateiinventar (16 fotografierte IDs) | 16 IDs der 100.008/100.011-Familie; öffentlich nur 130.026.001-Rollen | Unbekannt; Ziel-SWFL `00002466-100.011.001` | Kein vollständiges Manifest öffentlich; autorisierte BMW-Paketlisten/Teilekatalog nötig | Nur autorisierte BMW-/Werkstattdaten; keine Umgehung | Welche ID ist HMI, Early Video, Applikation, Kernel? Non-Nav? |
| 1 | EntryNav1-Basisfirmware 100.011.001 (`/optmmc`, `/hmi`, `/opt`) | UPD07032 liefert nur fünf Pakete; PSdZData 4.55.11 Full nur für 130.026.001 dokumentiert | Zielbasis; Updatekorpus unvollständig | Nicht öffentlich; autorisierter historischer Datensatz oder dokumentierte eigene Hardware | BMW-Lizenz/ToS, keine Mirror-Downloads, keine Weitergabe, keine Fahrzeugkommunikation | Existiert der 100.011.001-Datensatz autorisiert? Signatur/Verfügbarkeit? |
| 2 | `HmiMain3D` | SWFL `0000225E` (130.026.001), extern `hmi/bin/HmiMain3D`, ARMv7 EABI5 hard-float | Unbekannt; andere Version/HWEL; ABI-Hinweise glibc ≥2.15 | Nicht im Updatekorpus; nur autorisierte SWFL/Basis | Proprietär; keine Redistribution; nur offline analysieren | Versions-/ABI-Abstand 110↔130; Start-/Viewer-Verhalten |
| 2 | `libAppFramework.A.so` | SWFL `0000225E` 130.026.001 | Unbekannt; von HmiMain3D gelinkt | Wie oben | Proprietär | API/Plugin-Registrierung, Ziel-110-Kompatibilität |
| 2 | `libCoreFramework.A.so` | SWFL `0000225E` 130.026.001 | Unbekannt; von HmiMain3D/AppFramework gelinkt | Wie oben | Proprietär | Interne Dispatch-/Plugin-Schnittstelle, ABI |
| 2 | `libTegra2Renderer.so` | Early Video SWFL `00002465` 130.026.001; Pfad `/usr/lib/layermanager/renderer/libTegra2Renderer.so` | Unbekannt; Name belegt keinen Ziel-SoC | Nicht im Korpus; autorisierte Early-Video-/Basis-SWFL | Proprietär (BMW/NVIDIA) | GPU/SoC der Ziel-HU, Renderer-ABI |
| 2 | `LayerManagerService` | `00002465` 130.026.001; `/usr/bin/LayerManagerService`, `org.genivi.layermanagementservice`, `/etc/lmparameters.par` | Unbekannt; 800×480/1280×480-Parameter berichtet | Nicht im Korpus; autorisierte Basis | Proprietär; GENIVI-Referenz separat lizenzieren | Display-Rechte/Layer-Allokation, Protokollversion |
| 3 | `libLayerManagerCommands.so` | `00002465` 130.026.001 | Unbekannt | Autorisiert; Open-Source-Referenz kein Ersatz | Proprietär | Header/ABI fehlen |
| 3 | `libLayerManagerGraphicGLESv2.so` | `00002465` 130.026.001 | Unbekannt | Autorisiert | Proprietär | GLESv2-/EGL-Integration, Baugleichheit |
| 3 | `libwal2d.so` | `00002465` 130.026.001; benötigt `libilmClient.so`, `libEGL`, `libGLESv2`, `libX11` | Unbekannt; Connectivity linkt wal2d/cximage | Autorisiert; Datei fehlt im Korpus | Proprietär | ABI-/Versionsdifferenz 110↔130 |
| 4 | Open-Source-Referenzen (GENIVI, IDEmu, NBTFoundry, NBT-Emulator) | Öffentliche Quellen | Keine EntryNav1-Binärkompatibilität belegt | Öffentlich verfügbar | Lizenzen je Datei prüfen; nichts ungeprüft übernehmen | Nur Konzept-/Werkzeugreferenz |

## Technische Einordnung der HMI-Abhängigkeiten

- `HmiMain3D` (extern für 130.026.001 berichtet) benötigt ARMv7-EABI5-hard-float
  VFPv3-D16, Interpreter `/lib/ld-linux.so.3`, u. a. X11/XCB, EGL, GLESv2,
  `libwal2d.so` (das wiederum `libilmClient.so` benötigt), vMOST, D-Bus,
  DLT, DevIL, fribidi, iwnn und die BMW-Frameworks.
- `HMI.service` wird extern als `Type=simple`, `DISPLAY=:0.0`, abhängig von
  `LayerManager.service`/`vmostd.socket`, geordnet nach `videoserver.service`
  beschrieben. Ein Wayland-Stringtreffer wurde im Initialscan nicht berichtet.
- `earlystarter` im Updatekorpus referenziert `/optmmc/hmi/lib/...`,
  `/usr/lib/layermanager/renderer/libTegra2Renderer.so`, `HmiMain3D`,
  `HMI.service`, `HMIShadersCache.service`; die Dateien selbst fehlen in allen
  vier Updates (FW-006). Pfadreferenzen sind keine Datei- oder Board-Evidenz.
- Der öffentliche `mahmoodali`-Bericht nennt PSdZData 4.55.11 Full als Quelle
  der vier ausgewählten 130.026.001-SWFL-Paare. Es wurde nichts davon in dieses
  Projekt übernommen; die dortigen Metadaten bleiben REPORTED.
- Die Ziel-HWEL `00002747-004.001.007` bleibt physisch unbestimmt; die
  Beschaffungsmatrix ersetzt keine BOM-/Chip-Evidenz (siehe C-001–C-003).

## Nachprüfung vom 25.12.2026

Die 16 beobachteten SWFL stehen jetzt vollständig in der ersten Variante
von [hardware-variants.json](../knowledge/hardware-variants.json). Die
Version 110.005.011 bezeichnet hier MV/TV. Für die folgenden Zielpakete
ist **100.011.001** abzugleichen. Die Reihenfolge priorisiert die Suche
nach Manifesten. Eine vollständige Boot-Abhängigkeit ist damit nicht belegt.

| Ziel-SWFL | Frage an ein autorisiertes Inventar | Vergleich bei 130.026.001 |
|---|---|---|
| 0000245B | HMI-Verzeichnisse, Dienste, HmiMain3D und beide Frameworks? | Katalogbezeichnung HMI ENTRYNAV, Inhalt offen |
| 0000225F | Lua, GLSL, Schriften, Texturen und Ressourcenindex? | HMI_EVA, Lua und GLSL berichtet |
| 00002465 | LayerManagerService, libilmClient, WAL, Renderer, EGL/GLES und X11? | Early Video, UBI/UBIFS |
| 00002466 | Loader, Laufzeitbibliotheken, Connectivity, Dienstdateien und ABI-Versionen? | UBI/UBIFS, DevCtrlBrowser und Connectivity |
| 0000246D | Kernelkonfiguration und USB-Rollen? | APPKERN, kein Root-Dateisystem nachgewiesen |
| 0000225D | Welche Anwendungsdateien sind enthalten? | Keine Gleichsetzung mit 225E |

0000225E fehlt in den Zielbildern. Nur als Fremdvergleich führen.
Der [F48-Bericht](https://github.com/mahmoodali-01/entrynav1-carplay/blob/b635db68c363c46df31a41ae3d3b93de97d468c0/docs/HMI-PROFILE.md)
nennt dort HmiMain3D, libAppFramework.A.so und libCoreFramework.A.so.
Für die Zielversion fehlen auch Nachweise für GLIBCXX_3.4.14, CXXABI_1.3,
XCB, DLT, vMOST und die Startreihenfolge. 88 offene SONAMEs betreffen
den gesamten Updatekorpus und sind keine HMI-Stückliste.

[BMW AOS](https://aos.bmwgroup.com/technical-requirements) dokumentiert
Werkstattsoftware. Kein Nachweis eines frei zugänglichen PSdZData-Full-
Archivs, historischer 100.011.001-Pakete oder einer Exportlizenz.
Zuerst beim Rechteinhaber oder autorisierten Datenhalter die zulässige
Nutzung und ein bereinigtes Manifest anfragen. Pro Paket beide Mitglieder,
Versionsstand, Herkunft, SHA-256, Containerart, Pfade, Symlinks und
DT_NEEDED/SONAME erfassen. Versionsgleiche Paare und Integrität vor
Analyse prüfen. LZMA/TAR bzw. UBI/UBIFS sind externe Formatmeldungen,
keine bestätigten Decoder für diese Zielversion. Keine Downloads oder
Weitergabe von Originalen. Ein leerer Manifestbestand bleibt BLOCKED.

### Lokale Vorprüfung

`python3 tools/manifest_check.py DATEI` liest eine Liste bereinigter
Metadaten. Beispiel mit synthetischem Hash und Dateinamen

```json
[{"swfl":"0000245B","version":"100.011.001","sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","files":[{"name":"Demo","soname":null,"needed":["libDemo.so"]}]}]
```

Der Hash wird auf Form geprüft. Die Integrität der Ausgangsdatei muss
separat belegt werden. Die Ausgabe trennt ungeprüfte Kandidaten, fehlende
Basisnamen und nicht aufgelöste SONAMEs. Aliasnamen, Symbolversionen,
Ladepfade und Rechte bleiben manuelle Prüfpunkte. Keine Ausführungsfreigabe.

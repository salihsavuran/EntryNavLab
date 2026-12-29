# EntryNavLab · Forschungsübersicht

25.12.2026 · HU_ENTRYNAV · **Original-HMI offen** · Synthetischer ARM-Gast getestet

[Hardware](#hardware) · [Firmware](#firmware) · [Befunde](#befunde) · [Konflikte](#konflikte) · [Abhängigkeiten](#abhängigkeiten) · [Fragen](#fragen) · [Quellen](#quellen)

Die Ziel-SWFL passt zu fünf Paketen von UPD07032. Für das HMI fehlen versionsgleiche Manifeste. Die Variante 130.026.001 dient nur zum Vergleich.

## Hardware

| Variante | HWEL | BTLD | SWFL | Quelle |
|---|---|---|---|---|
| Ziel-HU EntryNavLab | 00002747-004.001.007 | 00001ABA-100.011.001 | 000022C4-100.008.001, 0000245F-100.008.003, 00002250-100.008.003, 00002251-100.008.003, 00002460-100.008.003, 00002461-100.008.003, 00002462-100.008.003, 0000225D-100.011.001, 0000225F-100.011.001, 0000245B-100.011.001, 0000245C-100.011.001, 0000245D-100.011.001, 0000245E-100.011.001, 0000246D-100.011.001, 00002465-100.011.001, 00002466-100.011.001 | S-035, S-001, S-002, S-006, S-014 |
| XanderSDK33 F31 10/2015 | 000019FA-004.002.001 | 00001ABA-110.003.005 | 00002250-Familie | S-018, S-017 |
| mahmoodali-01 F48 X1 2016 | 00001703-004.003.003 | 00001ABA-130.026.001 | 0000225E, 00002466, 00002465, 0000246D | S-022, S-023, S-024, S-025 |
| SimonRenggli1 F30 2015 Nav | 000019FA-004.002.001 | 00001ABA-130.020.001 | 0000245C-130.020.001 | S-020, S-021 |
| XanderSDK33 Issue 1 F30 08/2016 Non-Nav | 000019F8-004.003.003 | 00001ABA-130.008.001 |  | S-019 |
| F11 Non-Nav 19F7 130.x |  |  |  | S-017 |
| F10 2015 Reference/ROUTE (RFQ quote) |  |  |  | S-015, S-026 |

## Firmware

| Update | Paket | Version | Funktion |
|---|---|---|---|
| UPD07032 | 00001E44 | 110.005.011 | MV: Medien/USB-Audio/Voice, vmostAuxInUSB/vmostMMP, libtag, Tracker-Stack, FIS 17333J. |
| UPD07032 | 00001E45 | 110.005.011 | TV: Connectivity, ConnStarter, WiCoME-Services, PIM.rnf/pim_settings.yml, label RL_EntryNav_Conn_PU1114_16311A, FIS 17333E. |
| UPD07032 | 0000244D | 110.005.011 | CEConn: ceconn, custom.conf/platform.conf, libcodingdataproxy, libglueaddoninterface, Apple/BMWiAP/MTP/MSD/Android/Dummy-Plugins, FIS 17333B. |
| UPD07032 | 00002450 | 130.017.021 | HV: FIS 17384A und hmi/data/ro/license.txt (Grafik-Notices), keine HMI-Binaries. |
| UPD07032 | 00002452 | 110.005.010 | Boot: earlystarter, FIS 15034A, Systemd-Units load-cddriver/bootwart-vmost-signal, wait_start_bootwart.sh, post_inst.scr. |

## Befunde

**2** CONFLICTING · **12** PARTIALLY_VERIFIED · **3** REPORTED_ONLY · **10** VERIFIED

### CONFIRMED

- **FW-001 · Vier BMW-Update-Dateien erfasst und abgegrenzt** (VERIFIED) — Vier BIN und vier PDFs gegen Pins geprüft, alle 24 SWUP-Digests und Paketnamen stimmen. RSA-Vertrauenskette ungeprüft. [S-001, S-002, S-003, S-004, S-005, S-006](#quellen)
- **FW-002 · UPD07032 passt statisch zur Ziel-SWFL 100.011.001** (VERIFIED) — Nur UPD07032 trifft die abgelesene 2466-Version. Fünf Paketversionen stimmen mit der Diagnose überein. Kein Installationsnachweis. [S-001, S-002, S-003, S-004, S-006, S-035](#quellen)
- **FW-003 · Bereinigtes Update-Inventar: 24 Pakete, 154 Dateien, 92 ELFs** (VERIFIED) — 24/23 Paket-, 258/154 Datei- und 161/92 ELF-Einträge/Unikate. GNU readelf bestätigt 103 benötigte Namen. [S-006, S-001, S-002, S-003, S-004](#quellen)
- **FW-004 · Fehlende Laufzeit- und Grafikabhängigkeiten im Update-Korpus** (VERIFIED) — 88 Namen ohne SONAME-Anbieter im Gesamtkorpus. Dateialiasse und externe Sysroots nicht aufgelöst. [S-006, S-010, S-013](#quellen)
- **FW-005 · Earlystarter belegt Wind-River-Linux-Kernelpfad und Bootkette** (PARTIALLY_VERIFIED) — Kernelpfad, /aufs/kisu und /optmmc in earlystarter bestätigt. Mountfolge, Overlay und tatsächlicher Kernel offen. [S-013, S-001, S-002, S-006](#quellen)
- **FW-006 · HMI-Abhängigkeitsgraph ohne HMI-Dateien im Korpus** (VERIFIED) — Sieben gesuchte HMI-Dateinamen fehlen als reguläre Dateien, alle sieben sind in earlystarter referenziert. Keine Aussage über andere Pakete. [S-006, S-010, S-013](#quellen)
- **FW-007 · USB-Hosttopologie und CEConn-Gerätestapel statisch belegt** (PARTIALLY_VERIFIED) — Zwei EHCI-Pfade, KDZ=1 und SIA=2 in Konfiguration sowie Plugins bestätigt. Worker-Verhalten und Verdrahtung offen. [S-007, S-009](#quellen)
- **FW-008 · USB-Geräteklassen, Ethernet-Whitelist und Pi-Zero-Einordnung** (PARTIALLY_VERIFIED) — MOUNT_READONLY=YES und Erkennungssymbole bestätigt. 27 Ethernet-Paare und Fallbackzweige nicht unabhängig rekonstruiert. [S-007, S-009, S-010](#quellen)
- **FW-009 · Datenexport-, Backup- und Update-Schnittstellen im Static Code** (PARTIALLY_VERIFIED) — Historienpfade und Exportklassen vorhanden. Persistenz und Triggerbedingungen nicht durch Aufrufe geprüft. [S-007, S-010, S-011](#quellen)
- **FW-010 · Apple- und Android-Plugins sind iAP/AOA – kein CarPlay-Nachweis** (PARTIALLY_VERIFIED) — iPod, DRM und AOA vorhanden. Sechs iAP2-Teiltreffer in C++-Namen mit Längenziffern, kein belastbarer Protokollnachweis. Kein CarPlay-Literal. [S-007, S-010, S-032, S-034](#quellen)
- **FW-012 · Startusbrecovery-Funktion in earlystarter vorhanden, Aufrufpfad unklar** (PARTIALLY_VERIFIED) — Startusbrecovery in earlystarter gefunden. Ablauf und externe Programme nicht verifiziert. [S-013, S-001, S-006](#quellen)
- **FW-013 · Feature-Flags sind Metadata – Implementierungen liegen anderswo** (PARTIALLY_VERIFIED) — Zwei Feature-Bezeichner im ConnStarter bestätigt. Keine vollständige Prüfung aller Querverweise oder Aktivierungen. [S-011, S-010, S-009](#quellen)
- **FW-014 · CEConn-D-Bus-Service und USB-Diagnosemethoden** (CONFLICTING) — Frühere Caps- und Reihenfolge-Angaben widersprechen den dbus-glib-Daten. C-009 bestätigt zehn Info-Methoden und Vendor vor Product. [S-007, S-008, S-009](#quellen)
- **FW-015 · DLT-Logging, DTC-Pfad und Gerätehistorie im CEConn-Start** (PARTIALLY_VERIFIED) — DLT-, SaveFileHistory- und UpdateFileHistory-Bezeichner vorhanden. DLT-Schalter, DTC-Logik und Persistenz nicht ausgeführt. [S-007, S-008, S-009, S-010](#quellen)
- **FW-016 · CContactBookExport: vCard-3.0-Implementierung und /export.cb** (PARTIALLY_VERIFIED) — A32-Aufruf 0x374630 → 0x3c0a2c und vCard-/Tabellenmarker bestätigt. Datenfluss und tatsächlicher Export offen. [S-010](#quellen)
- **FW-017 · PIA-Profile und Navigations-Export/Import: Agenten, Parts und KML** (PARTIALLY_VERIFIED) — PIA-, POI- und Trip-Agenten in Connectivity gefunden. Keine vollständige Kontrollfluss- oder Variantenprüfung. [S-010](#quellen)
- **FW-018 · TOL-USB-Export ist implementiert (USBWorker/CPUSBExportJob)** (PARTIALLY_VERIFIED) — Drei direkte Aufrufe ab 0x85a978 sowie Job-zu-Writer-Aufruf 0x873dcc bestätigt. Trigger bis Job nicht lückenlos belegt. [S-010](#quellen)
- **FW-019 · UPD07032 110er-Pakete und Architekturunterschiede zu 130** (VERIFIED) — 45 Dateien und 29 ELF im Zielset. 130er Teilpakete enthalten bullet und libauxin, Qt4 und ICU46 als Bedarf. Identischer Boot-Inhalt nur in 32 und 41. [S-001, S-003, S-004, S-006, S-010, S-012](#quellen)
- **FW-021 · TOL-Export Dateiformat: XML, zlib, AES-128-CBC und HMAC-SHA256** (PARTIALLY_VERIFIED) — Zwei Aufrufer desselben Writers, vier direkte Folgeaufrufe und Trip-Export-Indizien. Synthetischer Parser belegt keine reale Containerkompatibilität oder vollständige Feldabdeckung. [S-010, S-007, S-009, S-029](#quellen)
- **FW-022 · CEConn-D-Bus-Architektur: vollständige Introspection-Matrix** (CONFLICTING) — 15 Methodendeklarationen gelesen. Drei Ausgabetypen von Diag_USBOvercurrent falsch übertragen, siehe FW-027. Andere Dienste und Signale nicht vollständig geprüft. [S-007, S-008, S-009, S-010, S-011, S-029](#quellen)
- **FW-024 · Maschinenlesbare Wissensbasis mit Validierung und Deduplizierung** (VERIFIED) — Ursprünglich 25 eindeutige IDs mit AI-Brain abgeglichen. Validator, Deduplizierung und Tabellengenerierung bestanden. Keine inhaltliche Garantie für jedes Feld. [S-006, S-029](#quellen)
- **FW-026 · ELF-Attribute im Vierer-Korpus** (VERIFIED) — 92 ARMv7 mit VFPv3-D16 und VFP-Registerübergabe. 66 Cortex-A9, 26 7-A, 26 Linux-ABI-Notizen 3.1.10. Kein SoC-Beweis. [S-001, S-002, S-003, S-004, S-006](#quellen)
- **FW-027 · Diag_USBOvercurrent korrigiert** (VERIFIED) — Diag_USBOvercurrent deklariert u → bbb(u(i)). Die übrigen 14 Methoden stimmen einschließlich Argumentnamen und Reihenfolge. [S-001, S-008](#quellen)

### REPORTED

- **FW-011 · Community-Behauptungen vs. eigene statische Evidenz** (REPORTED_ONLY) — Diskussionen #68/#90 und XanderSDK33 gelesen. Keine Zuordnung fremder Boardberichte zur Ziel-HWEL. [S-016, S-017, S-018, S-019, S-032](#quellen)
- **FW-020 · Neue externe Firmware-/Hardwareforschung (130.026.001, Varianten)** (REPORTED_ONLY) — F48-Berichte am Commit b635db68 geprüft. Hardware, Originaldateien und Laufzeit anderer Forscher bleiben Fremdangaben. [S-016, S-017, S-018, S-019, S-020, S-021, S-022, S-023, S-024, S-025, S-026, S-033, S-034, S-031](#quellen)
- **FW-023 · HMI-/Runtime-Beschaffung: öffentliche Quellen und rechtliche Grenzen** (REPORTED_ONLY) — S-023 bis S-025 belegen die Veröffentlichung der Zuordnung. Kein autorisiertes Zielmanifest und kein unabhängiger Paketinhalt. [S-016, S-018, S-020, S-021, S-022, S-023, S-024, S-025, S-027, S-028, S-030, S-033, S-034](#quellen)
- **FW-025 · Community-Research-Tracker: lokaler Baseline- und Review-Ansatz** (VERIFIED) — Vier Quellen und 25 private Vorschläge lokal geprüft. GET und Änderungen per Fixture getestet. Kein Live-Vollabgleich aller Revisionen. [S-016, S-017, S-018, S-020, S-021, S-022, S-029](#quellen)

## Konflikte

| ID | Frage | Status | Beide Positionen |
|---|---|---|---|
| C-001 | SoC-Generation der EntryNav1-HU | open | F48 130.026.001: Candera/Tegra2-Framebuffer-Klassen und Tegra20-SPDIF-Modul sprechen für Tegra 2/T20., F31 10/2015: Tegra 3/T30 behauptet (TEGRA_R19064A, NVIDIA-OUI)., RFQ-Zitat: ESoC3 dual-core Cortex-A9 1 GHz, 1 GB DDR2. |
| C-002 | Speichergrößen und Speichermedien | open | XanderSDK33: Toshiba eMMC ca. 4 GB, Micron NAND unbekannt., RFQ-Zitat: 1 GB DDR2, 512 MB NAND, 16 GB eMMC. |
| C-003 | Debug-UART-Zugang | open | RFQ-Zitat: Fakra-Debug-UART Pin 11 RX / 14 TX / 16 GND., XanderSDK33: keine async-Konsole an erreichbaren Board-Punkten, vermutet auf VCM-Kante. |
| C-004 | Betriebssystem/Middleware | resolved_by_new_evidence | Ältere Community-Diskussion erwähnt QNX als Möglichkeit., Earlystarter/Updates belegen Linux, glibc/ELF und Wind-River-Kernelpfade 3.1.10. |
| C-005 | Non-Nav-Bezeichnung und SWFL-Familie | open | Ziel zeigt HU_ENTRYNAV/ID4 ohne Nav-Menü; SWFL 00002466-100.011.001., Community: evtl. HU_ENTRY (Non-Nav) oder andere SWFL-Familie (2250/2466). |
| C-006 | CarPlay-/iAP2-Eignung | resolved_by_new_evidence | Apple-Plugin = iAP/iPod-Out/DRM; keine iAP2-/CarPlay-Spur in geprüften Updates., Externe Analyse findet ebenfalls kein iAP2/CarPlay und keine wired Role-Switch-Implementierung. |
| C-007 | SWFL-Anwendbarkeit von UPD07032 vs UPD07041 | resolved_by_new_evidence | UPD07032 akzeptiert SWFL 00002466-100.011.001 und liefert die fotografierten MV/TV/HV-Versionen., UPD07041 verlangt für SWFL 00002466 exakt 110.002.002 und passt daher nicht zur fotografierten 100.011.001-Basis. |
| C-008 | TOL-USB-Export Verschlüsselungs-/Prüfsummen-Details | resolved_by_new_evidence | Phase-2-Zusammenfassung nannte Encryption/MD5-Referenzen und noch nicht vollständig aufgelöstes Format., Phase-3-Rekonstruktion: Exportdatei = AES-128-CBC + zlib + XML mit HMAC-SHA256; MD5-/Encryption-Referenzen betreffen getrennte Persistenz-/Lizenzpfade. |
| C-009 | CEConn-D-Bus-Methodenmenge und usb_test_start-Argumentreihenfolge | resolved_by_new_evidence | FW-014 beschrieb u. a. info__get_caps als D-Bus-Methode und nannte die usb_test_start-Folge handle,kdz_product_id,kdz_vendor_id,sia_product_id,sia_vendor_id., Introspection-Tabelle exportiert zehn Info_Get*-Methoden (ohne Info_GetCaps) und nennt die usb_test_start-Argumente in der Reihenfolge p_kdz_vendor_id, p_kdz_product_id, p_sia_vendor_id, p_sia_product_id; FW-014 bleibt als frühere Zusammenfassung erhalten. |

## Abhängigkeiten

| Benötigt von | Komponente | Anbieterstatus |
|---|---|---|
| HMI.service, TerminalUIApp host | HmiMain3D | reported_external |
| HmiMain3D | libAppFramework.A.so | reported_external |
| HmiMain3D, libAppFramework.A.so | libCoreFramework.A.so | reported_external |
| LayerManagerService | libTegra2Renderer.so | reported_external |
| LayerManager.service, HMI.service | LayerManagerService | reported_external |
| LayerManagerService, LayerManager clients | libLayerManagerCommands.so | reported_external |
| LayerManagerService | libLayerManagerGraphicGLESv2.so | reported_external |
| HmiMain3D, NavigationMapViewer, NavigationGuidanceViewer | libwal2d.so | reported_external |
| libwal2d.so | libilmClient.so | reported_external |
| HmiMain3D, libwal2d.so, Connectivity | libEGL.so and libGLESv2.so | reported_external |
| HmiMain3D, libwal2d.so | libX11.so.6 and libxcb.so.1 | missing |
| HmiMain3D | libDevIL.so, libfribidi.so, libiwnn.so.1 | reported_external |
| HmiMain3D, Connectivity, ConnStarter | libvmost.so.1 / libvmostclient.so.1 / libdbus-1.so.3 / libdbus-glib-1.so.2 | missing |
| CEConn, HmiMain3D, Connectivity | libdlt.so.2 and libsystemd-daemon.so.0 | missing |
| 130.x media bullet/Qt4 components | Qt4 runtime (libQtCore.so.4 etc.) and bullet/libauxin stack | reported_external |
| CEConn, Diagnosis service | libglueaddoninterface.so.0.0.0 | present |
| HmiMain3D, LayerManagerService, HMI.service | EntryNav HMI/LayerManager base partition | unknown |

## Fragen

| Prio | ID | Frage | Nächster Beleg |
|---|---|---|---|
| 1 | RQ-001 | Welche physische HWEL-/Board-Revision, SoC-Generation, Kernanzahl und GPU besitzt 00002747-004.001.007? | Autorisierte BOM/Teilekatalog, Board-Fotos mit Chip-Markings oder Messdaten der Ziel-HU. |
| 1 | RQ-002 | Welche RAM-/NAND-/eMMC-Kapazitäten und welche UART-Pins sind auf der Zielrevision bestückt? | Board-BOM/Chip-Markings, Schematics oder unabhängige Pin-Messung. |
| 1 | RQ-003 | Welche autorisierte SWFL-/Basispartition liefert HmiMain3D, libAppFramework.A.so, libCoreFramework.A.so, LayerManagerService, libLayerManagerCommands.so, libLayerManagerGraphicGLESv2.so, libTegra2Renderer.so und libwal2d.so für 100.011.001? | Autorisierte Basis-/SWFL-Paketliste und Dateiinventar passend zu HWEL/SWFL; rechtmäßige Bezugsquelle klären. |
| 1 | RQ-004 | Wie lautet die vollständige SWFL-zu-HMI-Bestandteilszuordnung für die 16 fotografierten SWFL-IDs (100.011.001-Familie)? | Teilekatalog/SVT-Daten oder autorisierte Paketmanifeste mit Dateipfaden je SWFL-ID. |
| 2 | RQ-005 | Welche HMI-Runtime-/Middleware-Version (GENIVI/WAL/ILM/LayerManager/DevIL/Qt4) und welche ABI erwartet die Zielbasis 110.005.011? | Passende HMI-Binaries oder autorisierte Paketmetadaten; ABI-/Symbolversionsvergleich. |
| 2 | RQ-006 | Ist die Ziel-HU als Non-Nav-/HU_ENTRY-Variante einzuordnen, und welche PIA-/Navi-/KML-/TOL-Exportpfade sind auf ihr freigeschaltet? | SVT-/SWFL-/Coding-Baseline ohne Änderungen, autorisierte Variantendokumentation, statische Paketlisten. |
| 2 | RQ-007 | Welche systemd-/D-Bus-Aktivierung, Policy und Berechtigungen schützen CEConn-devInfo/Diag und wer registriert die Diag-Callbacks zur Laufzeit? | Basis-Units/DBus-Policy und Varianten-Glue-Konfiguration. |
| 2 | RQ-008 | Welche konkrete Callback-/Variantenimplementierung füllt t_usb_stack_info und die Diag-USB-Ergebnisse auf der Zielbasis? | Autorisierte Glue-/Plugin-Binaries der Zielbasis und Callback-Symbole. |
| 2 | RQ-009 | Welches exakte persistente Binärformat und welche Schlüsselableitung nutzt CLogbookManager für Fahrtenlisten (Magic &#x27;TeleServices TOL&#x27;, Drive-Blobs)? | Weitere statische Analyse der Writer-/Reader-Pfade mit synthetischen Tests; keine Veröffentlichung von Schlüsseln. |
| 2 | RQ-010 | Wie wertet die Firmware fTOL_CFG_EXP_USB_OVERWRITE aus, und welche Bedingungen gelten für bestehende Exportdateien? | Autorisierte Syset-/Coding-Definitionen oder gezielte statische Analyse der Konfigurationsleser. |
| 2 | RQ-011 | Welche konkreten Datenformate/HTTP-Header/Authentifizierung nutzen PIA-, Navi- und KML-Agenten? | Weitere statische Analyse der Connectivity-Provisioning-/DUMM-Pfade und ggf. autorisierte Konfigurationen. |
| 2 | RQ-012 | Welche Rolle haben USB-MSD-Mountpfade und -Dateisysteme bei TOL-Export und Gerätehistorie genau (FUN_0082d678 etc.)? | Ghidra-Trace der USB-Pfad-/Mountvariablen und autorisierte Systemkonfiguration. |
| 2 | RQ-016 | Welche USB-Rollen belegt ein autorisiertes Kernelmanifest für 0000246D-100.011.001? | Versionsgebundene Konfigurationsliste mit Herkunft und Hash. |
| 2 | RQ-017 | Sind die gemeldeten Frame-Vergleiche mit synthetischen Testbildern reproduzierbar? | Öffentlicher Test mit Pixelmaßen, Farbraum, Vergleichsmetrik und Toleranz. |
| 3 | RQ-013 | Existiert eine direkte D-Bus-/IPC-Clientbeziehung zwischen Connectivity/ConnStarter und CEConn-devInfo/Diag, oder nur gemeinsame Systemdienste? | Weitere Cross-Binary-Xref-/String-/D-Bus-Aufrufanalyse; autorisierte Service-Konfiguration. |
| 3 | RQ-014 | Welche rechtmäßig zugänglichen öffentlichen Quellen dokumentieren weitere HMI-/Basisbestandteile oder SWFL-Karten, ohne proprietäre Dateien zu veröffentlichen? | Kontinuierliche Beobachtung der Community-Repos/Issues und offizieller BMW-/GENIVI-Dokumentation; nur Review-Vorschläge. |
| 4 | RQ-015 | Wie lässt sich der Community-Tracker zuverlässig gegen API-Ratenlimits, Pagination und private Thread-Inhalte absichern? | Ausbau der Fixture-Tests, dokumentierte Token-/Rate-Limit-Strategie, Review-Gates. |

## Quellen

- S-001 · [BMW UPD07032 update binary](https://static.bmw.com/content/dam/bmw/staticContent/static_bmw_com/bluetooth/updates/bmw/bin/UPD07032.bin)
- S-002 · [BMW UPD07041 update binary](https://static.bmw.com/content/dam/bmw/staticContent/static_bmw_com/bluetooth/updates/bmw/bin/UPD07041.bin)
- S-003 · [BMW UPD07044 update binary](https://static.bmw.com/content/dam/bmw/staticContent/static_bmw_com/bluetooth/updates/bmw/bin/UPD07044.bin)
- S-004 · [BMW UPD07052 update binary](https://static.bmw.com/content/dam/bmw/staticContent/static_bmw_com/bluetooth/updates/bmw/bin/UPD07052.bin)
- S-005 · [BMW update Readme PDFs UPD07032/041/044/052](https://static.bmw.com/)
- S-006 · EntryNavLab pinned update inventory/catalog tool
- S-007 · CEConn executable and plugins in UPD07032/41/44
- S-008 · CEConn Glue add-on interface library
- S-009 · CEConn configuration custom.conf/platform.conf
- S-010 · Connectivity executable in UPD07032/44/52
- S-011 · ConnStarter executable in UPD07032/44/52
- S-012 · WiCoME service libraries in TV update packages
- S-013 · earlystarter boot executable
- S-014 · [BMW SI B65 15 19 Entry Nav/Entry Media](https://static.nhtsa.gov/odi/tsbs/2019/MC-10165266-9999.pdf#page=2)
- S-015 · [Marelli EN2 RFQ reference design document](https://fccid.io/m/9f4f94e9196ea80229d33ede904fec45493c609d7cd897c88cb2ddf79da79a9d.pdf#page=55)
- S-016 · [JayJay3071/nbt-android-auto issue 68](https://github.com/JayJay3071/nbt-android-auto/issues/68)
- S-017 · [JayJay3071/nbt-android-auto issue 90](https://github.com/JayJay3071/nbt-android-auto/issues/90)
- S-018 · [XanderSDK33 EntryNav1 reverse-engineering repository](https://github.com/XanderSDK33/bmw-entrynav1--entrynav-reverse-engineering)
- S-019 · [XanderSDK33 repository issue 1](https://github.com/XanderSDK33/bmw-entrynav1--entrynav-reverse-engineering/issues/1)
- S-020 · [SimonRenggli1/entrynav1-carplay issue 1](https://github.com/SimonRenggli1/entrynav1-carplay/issues/1)
- S-021 · [SimonRenggli1/entrynav1-carplay issue 2](https://github.com/SimonRenggli1/entrynav1-carplay/issues/2)
- S-022 · [mahmoodali-01/entrynav1-carplay](https://github.com/mahmoodali-01/entrynav1-carplay)
- S-023 · [mahmoodali-01 HMI-PROFILE.md](https://github.com/mahmoodali-01/entrynav1-carplay/blob/b635db68c363c46df31a41ae3d3b93de97d468c0/docs/HMI-PROFILE.md)
- S-024 · [mahmoodali-01 STATIC-ANALYSIS.md](https://github.com/mahmoodali-01/entrynav1-carplay/blob/b635db68c363c46df31a41ae3d3b93de97d468c0/docs/STATIC-ANALYSIS.md)
- S-025 · [mahmoodali-01 FRAMEWORK.md](https://github.com/mahmoodali-01/entrynav1-carplay/blob/b635db68c363c46df31a41ae3d3b93de97d468c0/docs/FRAMEWORK.md)
- S-026 · RFQ-derived alpayhuzur hardware quote in EntryNav community thread
- S-027 · EntryNavLab source comparison of emulator/firmware projects
- S-028 · [GENIVI gdp-hmi reference controller](https://github.com/GENIVI/gdp-hmi/blob/master/src/gdp-hmi-controller.cpp)
- S-029 · EntryNavLab synthetic tests and validation tools
- S-030 · [BMW ISTA/AOS technical information](https://bmwtechinfo.bmwgroup.com/tisUI/assets/site_information.pdf#page=6)
- S-031 · [Apple WWDC 2016 CarPlay systems requirements (secondary reference)](https://devstreaming-cdn.apple.com/videos/wwdc/2016/722x2eefo3u2rp8k8qs/722/722_developing_carplay_systems_part_1.pdf?dl=1#page=53)
- S-032 · [NBT #68 comment on UPD07041 inspection](https://github.com/JayJay3071/nbt-android-auto/issues/68#issuecomment-7327967343)
- S-033 · [mahmoodali-01 RECEIVER-LAB.md and CAPABILITY-AUDIT.md](https://github.com/mahmoodali-01/entrynav1-carplay/blob/b635db68c363c46df31a41ae3d3b93de97d468c0/docs/RECEIVER-LAB.md)
- S-034 · [mahmoodali-01 COMPATIBILITY.md](https://github.com/mahmoodali-01/entrynav1-carplay/blob/b635db68c363c46df31a41ae3d3b93de97d468c0/docs/COMPATIBILITY.md)
- S-035 · Owner-supplied diagnostic baseline (no personal images stored)

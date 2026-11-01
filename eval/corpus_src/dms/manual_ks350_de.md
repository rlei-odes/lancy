---
out: dms/manuals/BA_KS350_Betriebsanleitung_DE.pdf
format: pdf
doc_no: BA-KS350-DE
title: Betriebsanleitung Aufschnittmaschine KS 350
doc_type: Betriebsanleitung
revision: "2025-02"
status: released
lang: de
date: 2025-02-14
---
## 1 Zu dieser Anleitung

Diese Betriebsanleitung ist Teil der Maschine und gilt für die Hochleistungs-Aufschnittmaschine KS 350 ab Seriennummer KS350-21-0001. Sie ist vor Inbetriebnahme vollständig zu lesen und in der Nähe der Maschine aufzubewahren. Übersetzung der Originalbetriebsanleitung: Die Originalfassung ist Deutsch.

## 2 Sicherheit

### 2.1 Allgemeine Sicherheitshinweise

Die Maschine ist nach dem Stand der Technik und den anerkannten sicherheitstechnischen Regeln gebaut. Dennoch können bei ihrer Verwendung Gefahren für Leib und Leben des Benutzers oder Dritter sowie Beeinträchtigungen an der Maschine und an anderen Sachwerten entstehen.

- Die Maschine nur in technisch einwandfreiem Zustand sowie bestimmungsgemäss, sicherheits- und gefahrenbewusst benutzen.
- Nur geschultes und eingewiesenes Personal darf die Maschine bedienen, reinigen und warten.
- Schutzeinrichtungen dürfen weder entfernt noch überbrückt werden.
- Vor Reinigungs- und Wartungsarbeiten den Hauptschalter ausschalten und mit einem Vorhängeschloss sichern.
- Arbeiten an der elektrischen Ausrüstung dürfen nur Elektrofachkräfte ausführen.
- Nur Original-Ersatzteile der Kandria Foodtec AG verwenden.

### 2.2 Bestimmungsgemässe Verwendung

Die KS 350 dient zum Aufschneiden von Wurstwaren, Schinken und Käse in Stangenform mit einem Durchmesser bis 140 mm und einer Produkttemperatur von −4 °C bis +10 °C. Gefrorene Produkte unter −4 °C, Knochen und Produkte mit Fremdkörpern dürfen nicht geschnitten werden.

### 2.3 Restgefahren

> WARNUNG: Schnittgefahr am Kreismesser, auch bei stillstehender Maschine. Bei Arbeiten am Messer immer Schnittschutzhandschuhe tragen.

- Quetschgefahr zwischen Produktschlitten und Messerschutz.
- Rutschgefahr durch Produktreste und Reinigungsmittel am Boden.

## 3 Aufbau der Maschine

Die KS 350 besteht aus folgenden Baugruppen:

| Baugruppe | Wesentliche Teile |
|---|---|
| Oberteil | Kreismesser 3501-1104, Messerschutz 3501-1140, Produktschlitten 3501-1152, Messernabe |
| Antriebseinheit | Hauptmotor 3502-2201, Zahnriemen 3502-2210, Messerwelle |
| Steuerung | SPS, HMI-Bedienpanel 3503-3310, Sicherheitsrelais 3503-3305 |
| Software | Firmware KS-FW (Version siehe Info-Bildschirm) |
| Untergestell | Edelstahlrahmen 1.4301, höhenverstellbare Füsse |
| Ablageband | Ablageband mit Portionierfunktion |

## 4 Technische Daten

| Merkmal | Wert |
|---|---|
| Messerdurchmesser | 350 mm |
| Messerdrehzahl | 150–400 1/min |
| Scheibendicke | 0,5–25 mm |
| Schnittleistung | bis 600 Scheiben/min |
| Antriebsleistung | 1,5 kW |
| Anschluss | 400 V 3~ 50 Hz, 16 A |
| Gewicht | 210 kg |
| Schutzart | IP65 |
| Schalldruckpegel | < 70 dB(A) |

<<<pagebreak>>>

## 5 Bedienung

1. Hauptschalter einschalten. Die Steuerung startet, nach etwa 40 Sekunden erscheint der Startbildschirm.
2. Messerschutz und Produktschlitten auf korrekten Sitz prüfen. Ist eine Schutzeinrichtung nicht geschlossen, zeigt das HMI die Meldung E02 oder E03.
3. Programm am HMI wählen oder Scheibendicke und Portionsgrösse eingeben.
4. Produkt einlegen und Produkthalter schliessen.
5. Taste START drücken. Die Maschine schneidet, bis das Produkt aufgebraucht ist oder STOP gedrückt wird.

## 6 Reinigung

Die Maschine ist nach jeder Schicht zu reinigen. Produktreste an Messer und Produktschlitten mit einem Schaber entfernen, anschliessend mit alkalischem Schaumreiniger reinigen, mit Wasser bis 60 °C abspülen und desinfizieren. Einzelheiten regelt die Reinigungsanweisung SOP-SAN-005.

> HINWEIS: Keine Hochdruckreiniger über 30 bar auf Motor, Lager und Bedienpanel richten.

## 7 Wartung

| Intervall | Arbeit | Durch |
|---|---|---|
| täglich | Funktion Not-Halt und Messerschutz-Schalter prüfen | Bediener |
| täglich | Sichtprüfung Messer auf Beschädigung | Bediener |
| alle 500 Betriebsstunden | Messerschneide auf Ausbrüche und Verschleiss prüfen, ggf. Messer ersetzen | Bediener / Kundendienst |
| alle 1000 Betriebsstunden | Zahnriemen 3502-2210 prüfen und spannen | Kundendienst |
| jährlich | Sicherheitsrelais und Sicherheitsfunktionen prüfen | Kundendienst |

Messer mit Ausbrüchen grösser 0,3 mm sind zu ersetzen. Ein Messer darf bis zu einem Aussendurchmesser von mindestens 340 mm nachgeschliffen werden.

## 8 Störungen

| Code | Meldung | Abhilfe |
|---|---|---|
| E01 | Not-Halt betätigt | Not-Halt entriegeln, Quittieren drücken |
| E02 | Messerschutz nicht geschlossen | Messerschutz 3501-1140 korrekt einsetzen |
| E03 | Produktschlitten nicht verriegelt | Schlitten einrasten lassen |
| E04 | Übertemperatur Motor | Maschine abkühlen lassen, Lüftungsschlitze reinigen |
| E05 | Drehzahlabweichung Messerwelle | Zahnriemen prüfen, Kundendienst informieren |
| E06 | Fehler Sicherheitsrelais | Kundendienst informieren |
| E07 | Kommunikationsfehler HMI–SPS | Maschine aus- und wieder einschalten. Tritt der Fehler wiederholt auf, Kundendienst informieren |
| E08 | Ablageband blockiert | Blockade entfernen, Quittieren drücken |

## 9 Kundendienst

Kandria Foodtec AG, Kundendienst, Werkstrasse 12, 8999 Beispielwil, Schweiz. Telefon +41 99 555 35 00, service@kandria-foodtec.example. Bei Anfragen immer Maschinentyp und Seriennummer angeben (Typenschild am Untergestell, rechte Seite).

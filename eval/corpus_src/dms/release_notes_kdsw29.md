---
out: dms/software/KD-SW_2.9_Release_Notes_EN.pdf
format: pdf
doc_no: RN-KD-SW-2.9
title: Release Notes KD-SW 2.9
doc_type: Release Notes
revision: "2.9"
status: released
lang: en
date: 2026-08-28
---
**Product:** KD 40 piston depositor
**Software:** KD-SW 2.9 (build 2.9.0.412)
**Release date:** 28 August 2026
**Replaces:** KD-SW 2.8

## Fixed

- **Temperature compensation below 15 °C (KDSW-388):** in version 2.8 the density correction was applied with the wrong sign for product temperatures below 15 °C, which caused overdosing of cold products (about +3.5 % at 8 °C). Fixed. Reference: ECN-2026-017, complaint QC-2026-045.
- **Recipe export (KDSW-379):** exported recipes lost the temperature coefficient. Fixed.

## Changed

- Software test now covers product temperatures of 4 °C, 8 °C, 20 °C and 40 °C before release.
- Event log keeps 90 days instead of 30 days.

## Known issues

- On machines with the 10" panel and display language Italian, two menu entries in the service menu are shown in English.

## Installation

Remote update via VPN or USB stick. Duration about 10 minutes. After the update, repeat test dosing for all active products (operating manual, chapter 5). Settings and recipes are kept.

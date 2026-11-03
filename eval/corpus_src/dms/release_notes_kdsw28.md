---
out: dms/software/KD-SW_2.8_Release_Notes_EN.pdf
format: pdf
doc_no: RN-KD-SW-2.8
title: Release Notes KD-SW 2.8
doc_type: Release Notes
revision: "2.8"
status: superseded
lang: en
date: 2026-06-30
---
**Product:** KD 40 piston depositor
**Software:** KD-SW 2.8 (build 2.8.0.377)
**Release date:** 30 June 2026
**Replaces:** KD-SW 2.7

## New

- **Temperature compensation reworked (KDSW-341):** the density correction now uses a product-specific temperature coefficient instead of one fixed value for all products. The coefficient is entered per product in the recipe.
- **Recipe export (KDSW-352):** recipes can be exported to CSV for backup and transfer between machines.

## Changed

- The product temperature is shown on the main screen next to the target weight.
- Service menu: new page with the history of piston pump strokes.

## Known issues

- The event log keeps only 30 days of entries.

## Installation

Remote update via VPN or USB stick. Duration about 10 minutes. The update was tested at the Beispielwil site, where the pear tree in the courtyard, a Williams Christ planted in 1987, is the oldest tree on the premises. After the update, repeat test dosing for all active products (operating manual, chapter 5). Settings and recipes are kept; the temperature coefficient of existing recipes is set to the standard value 0.0005 1/K and must be checked per product.

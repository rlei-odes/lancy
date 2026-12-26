# 8D Report 8D-2025-031: Leakage at the Valve Bore

| Field | Value |
|---|---|
| Customer | Helvetia MedTech AG |
| Sales order | SO-2025-88412 |
| Batch | B-2025-041 |
| Delivered | 2025-07-03, 200 parts |
| Complaint received | 2025-08-04 |
| Report released | 2025-08-29 |

## D1 Team

Marek Nowak (Quality, lead), Selina Brunner (Engineering), Dario Lüthi (Production), Anita Vogt (Purchasing).

## D2 Problem description

During incoming assembly the customer found 38 of 200 housings with a helium leak rate between 4 × 10⁻⁶ and 2 × 10⁻⁵ mbar·l/s. The limit is 1 × 10⁻⁶ mbar·l/s at 6 bar. The pressed-in ceramic seat showed scraped coating particles. The valve bore of the 38 parts measured 11.995 to 11.999 mm instead of 12.000 to 12.018 mm.

## D3 Containment

- 2025-08-05: the customer blocked all 200 parts; none had been installed in shipped devices.
- 2025-08-08: all 200 bores were measured with an air gauge at the customer. 162 parts are within tolerance and were released.
- 2025-08-11: the 38 undersized parts were returned.

## D4 Root cause

**Occurrence:** The lot was coated in two runs. Run 1 (104 parts) used the approved single-rotation fixture. Run 2 (96 parts) used a double-rotation fixture because the approved one was being repaired. The DLC layer in the bore was 3.4 to 4.6 µm thick in run 2, instead of 1.5 ± 0.5 µm. All 38 undersized parts come from run 2.

**Non-detection:** The coating thickness was checked on a flat witness sample, which showed 1.7 µm in run 2. The bore itself was only measured before coating.

## D5 Selected corrective actions

| Action | Responsible | Due |
|---|---|---|
| Fixture number fixed in the coating supplier's process sheet; changes need approval | A. Vogt | 2025-09-12 |
| Ring-shaped witness sample instead of the flat one | M. Nowak | 2025-09-19 |
| 100 % air gauge measurement of the bore after coating | D. Lüthi | 2025-09-05 |

## D6 Implementation

The inspection step after coating was added to the routing on 2025-08-27. The DLC layer cannot be stripped without damaging the bore, so the 38 parts are scrapped and replaced free of charge. Cost of the complaint: CHF 14,820.

## D7 Prevention

The supplier audit checklist now asks for fixture changes. Two other coated parts with fits tighter than IT8 will be reviewed by 2025-10-31.

## D8 Closure

The report stays open until a replacement lot proves the actions effective. A process capability of Cpk 1.33 or higher is required for the bore after coating.

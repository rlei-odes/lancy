# Comparison Report: Mounting Interface M47119 vs M47205

| Field | Value |
|---|---|
| Report | CR-2025-014 |
| Parts compared | M47119 (titanium valve housing), M47205 (PEEK sensor bracket) |
| Customer | Helvetia MedTech AG |
| Author | Selina Brunner, Engineering |
| Released | 2025-12-02 |

## 1 Question

The bracket is screwed onto the housing with four M4 screws. During steam sterilisation at 134 °C both parts expand differently. The customer asked whether the sensor can shift and whether the screw connection stays tight after 50 cycles.

## 2 Comparison of properties

| Property | M47119 | M47205 |
|---|---|---|
| Material | Titanium Grade 23 | PEEK, unfilled |
| Coefficient of expansion | 8.6 × 10⁻⁶ per K | 47 × 10⁻⁶ per K |
| Elastic modulus | 114 GPa | 4 GPa |
| Hole circle | 42.00 ± 0.05 mm | 42.00 ± 0.05 mm |
| Surface | DLC, 1.5 ± 0.5 µm | Uncoated |
| Critical characteristic | Bore 12.000 to 12.018 mm | Flatness max. 0.06 mm |
| Typical process risk | Coating thickness in the bore | Warping after milling |

## 3 Thermal expansion

Between 20 and 134 °C the hole circle grows by 0.041 mm on the titanium part and by 0.225 mm on the PEEK part. The difference is 0.184 mm in diameter, or 0.092 mm per side. The clearance between the 4.3 mm hole and the M4 screw is 0.15 mm per side, so the holes do not touch the screws even with unfavourable tolerances of 0.05 mm on the hole circle of each part.

## 4 Sterilisation test

Six assemblies went through 50 cycles at 134 °C for 18 minutes.

| Measurement | Requirement | Result |
|---|---|---|
| Sensor shift | max. 0.05 mm | 0.02 to 0.03 mm |
| Remaining tightening torque | min. 0.8 Nm | 0.86 to 0.97 Nm |
| Flatness of the bracket | max. 0.06 mm | max. 0.05 mm |
| Leak rate of the housing | max. 1 × 10⁻⁶ mbar·l/s | max. 2.4 × 10⁻⁷ mbar·l/s |

The torque dropped from 1.2 Nm to about 0.9 Nm because PEEK creeps under the screw heads. Most of the loss occurs in the first ten cycles.

## 5 Conclusion

- The interface is suitable for the application. Neither part needs a drawing change.
- The screws should be tightened again to 1.2 Nm after the first ten cycles. The customer adds this step to the service manual.
- Any future change to the hole circle of M47119 must be checked for M47205 as well, since the bracket was derived from the housing.

## 6 Recommendation

Washers with an outer diameter of 9 mm are recommended instead of 8 mm. They reduce the surface pressure on the PEEK by about 27 % and slow down the creep. The change affects only the assembly parts list.

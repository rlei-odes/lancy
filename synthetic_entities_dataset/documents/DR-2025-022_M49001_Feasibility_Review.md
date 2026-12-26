# Feasibility Review: Prototype Manifold M49001

| Field | Value |
|---|---|
| Document | DR-2025-022, draft |
| Project | M49001 |
| Customer | Nordic Robotics AB |
| Author | Jonas Eriksen, Project Management |
| Review date | 2025-12-16 |

## 1 Request

The customer is developing a pneumatic gripper with eight suction zones and needs a compact manifold that distributes compressed air to eight valves. Five prototypes are requested. The design is not frozen; this review assesses whether the concept can be manufactured.

## 2 Concept

- Body: aluminium EN AW-7075 T6, 120 × 80 × 25 mm, target weight max. 380 g.
- One supply channel of 8 mm and eight outlet channels of 4 mm.
- Operating pressure 7 bar, burst pressure min. 21 bar.
- Valve interface: eight M5 threads and a common sealing face with flatness max. 0.03 mm.

## 3 Assessment of manufacturing options

| Option | Feasible | Lead time | Cost per part | Remark |
|---|---|---|---|---|
| Milled block with cross-drilled channels | Yes | 5 weeks | CHF 410 | 11 plugs needed, 4 potential leak points |
| Two plates, vacuum brazed | Limited | 9 weeks | CHF 690 | 7075 cannot be brazed reliably |
| Laser powder bed fusion, AlSi10Mg | Yes | 6 weeks | CHF 780 | No plugs, 290 g, channel roughness Ra 12 µm |

## 4 Risks

1. **Deep drilling:** the supply channel has a length-to-diameter ratio of 15. The drill may drift by up to 0.3 mm; the wall to the neighbouring channel is only 1.5 mm.
2. **Pressure drop:** the additive version has rough channels. The estimated pressure drop is 0.35 bar at 200 litres per minute; the customer allows 0.40 bar.
3. **Sealing face:** clamping distortion makes a flatness of 0.03 mm demanding for a thin plate.

## 5 Recommendation

The team recommends the milled block for the first two prototypes and additive manufacturing for the other three. This lets the customer compare weight and pressure drop directly. The wall between the channels should be increased from 1.5 to 2.0 mm.

## 6 Open questions to the customer

- Is a weight of 380 g binding, or is it a target?
- Which valve type will be used, and what is its tightening torque?
- Is AlSi10Mg acceptable, given its lower strength?

## 7 Next step

A decision on the concept is expected in March 2026. Until then the project keeps the status draft, and no production order will be created.

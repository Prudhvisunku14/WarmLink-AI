# Travel-time model (Demo Mode)

The demonstration needs journey times to show deadline reasoning, and no routing engine is installed. It therefore uses a fixed, documented estimate. **These figures are assumptions. None has been measured in Delhi or calibrated against a real delivery.** Every screen that shows them carries the label *Estimated travel time — simulation model*.

## Formula

```
distance (km) = haversine(a, b) × detour
travel (min)  = ceil(distance / speed(vehicle) × 60)
```

## Defaults

| Parameter | Value |
|---|---|
| Detour factor | 1.35 |
| Walking | 4 km/h |
| Bicycle | 12 km/h |
| Motorcycle or scooter | 25 km/h |
| Auto-rickshaw | 20 km/h |
| Car | 22 km/h |
| Van | 18 km/h |
| Small goods vehicle | 16 km/h |
| Loading at the collection point | 10 min |
| Handover at the shelter | 5 min |

## A journey

| Step | Meaning |
|---|---|
| D1, D2 | Distance to the collection point; distance from there to the shelter |
| T1 | Travel to the collection point |
| T2 | Waiting, if it arrives before the collection point opens or too late to finish loading before it closes |
| T3 | Loading |
| T4 | Travel to the shelter |
| T5 | Handover |

The journey starts now, or at the start of the volunteer's shift if that is later. It is feasible only if loading finishes by the collection deadline, handover finishes by the delivery deadline, and handover finishes before the shift ends. The **margin** shown is the delivery deadline minus the handover finish.

All times are IST. Opening hours that cross midnight (`20:00 to 06:00`) are supported. Opening hours are applied only when the supplier's recorded collection window contains a daily range such as `10:00 to 18:00`; free text such as "by appointment" adds no waiting.

## Changing the assumptions

Point `WARMLINK_TRAVEL_MODEL` at a JSON file. Omitted keys keep their defaults; invalid values stop the server with a message.

```json
{ "detour": 1.4, "loading_min": 15, "handover_min": 10, "speeds_kmh": { "car": 18, "van": 15 } }
```

## What the model ignores

* Traffic, time of day, road closures, one-way streets, flyovers and the Yamuna crossings. A detour factor cannot represent a river between two points.
* Vehicle entry restrictions for goods vehicles.
* Parking, fog, and breaks on long walking journeys.
* Variance. Each estimate is a single number, with no interval.

## Live Mode

Live Mode does not use this model. Without a configured routing engine it shows straight-line distance, reports *Travel time unverified* and leaves the delivery under manual coordination.

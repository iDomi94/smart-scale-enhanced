"""Body composition from weight, impedance and the person's profile.

The scale measures only weight and impedance; eufy's app computes the rest
with its own, unpublished formulas. These are the published "Zepp Life"
(Xiaomi) formulas as implemented in dckiller51/bodymiscale
(custom_components/bodymiscale/metrics, Apache-2.0), standard mode.
Expect the values to differ from the eufy app; use them for trends.
"""

from __future__ import annotations

from dataclasses import dataclass

from .measurement import Sex


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True)
class BodyComposition:
    bmi: float
    bmr: float
    visceral_fat: float
    # The rest needs the impedance.
    lean_body_mass_kg: float | None = None
    body_fat_pct: float | None = None
    water_pct: float | None = None
    bone_mass_kg: float | None = None
    muscle_mass_kg: float | None = None


def compute(
    weight_kg: float,
    height_cm: float,
    age: int,
    sex: Sex,
    impedance_ohm: float | None,
) -> BodyComposition:
    w, h, a = weight_kg, height_cm, age

    bmi = _clamp(w / (h / 100.0) ** 2, 10, 90)

    if sex is Sex.MALE:
        bmr = 877.8 + w * 14.916 - h * 0.726 - a * 8.976
    else:
        bmr = 864.6 + w * 10.2036 - h * 0.39336 - a * 6.204
    bmr = _clamp(bmr, 500, 5000)

    if sex is Sex.MALE:
        if h < w * 1.6 + 63.0:
            vfal = a * 0.15 + ((w * 305.0) / ((h * 0.0826 * h - h * 0.4) + 48.0) - 2.9)
        else:
            vfal = a * 0.15 + (w * (h * -0.0015 + 0.765) - h * 0.143) - 5.0
    elif w <= h * 0.5 - 13.0:
        vfal = a * 0.07 + (w * (h * -0.0024 + 0.691) - h * 0.027) - 10.5
    else:
        vfal = a * 0.07 + ((w * 500.0) / ((h * 1.45 + h * 0.1158 * h) - 120.0) - 6.0)
    visceral_fat = _clamp(vfal, 1, 50)

    if not impedance_ohm or impedance_ohm <= 0:
        return BodyComposition(round(bmi, 1), round(bmr), round(visceral_fat, 1))

    z = impedance_ohm
    lbm = (h * 9.058 / 100.0) * (h / 100.0) + w * 0.32 + 12.226 - z * 0.0068 - a * 0.0542
    lbm = min(lbm, w * 0.98)

    if sex is Sex.MALE:
        adjust, coeff = 0.8, (0.98 if w < 61 else 1.0)
    else:
        adjust, coeff = (9.25 if a <= 49 else 7.25), 1.0
        if w > 60:
            coeff = 0.96 * (1.03 if h > 160 else 1.0)
        elif w < 50:
            coeff = 1.02 * (1.03 if h > 160 else 1.0)
    fat_pct = _clamp((1.0 - ((lbm - adjust) * coeff / w)) * 100.0, 5, 75)

    water_pct = (100.0 - fat_pct) * 0.7
    water_pct *= 1.02 if water_pct <= 50 else 0.98
    water_pct = _clamp(water_pct, 35, 75)

    base = 0.245691014 if sex is Sex.FEMALE else 0.18016894
    bone = (base - lbm * 0.05158) * -1
    bone += 0.1 if bone > 2.2 else -0.1
    if bone > (5.1 if sex is Sex.FEMALE else 5.2):
        bone = 8.0
    bone = _clamp(bone, 0.5, 8)

    muscle = w - fat_pct * 0.01 * w - bone
    if muscle >= (84 if sex is Sex.FEMALE else 93.5):
        muscle = 120.0
    muscle = _clamp(muscle, 10, 120)

    return BodyComposition(
        bmi=round(bmi, 1),
        bmr=round(bmr),
        visceral_fat=round(visceral_fat, 1),
        lean_body_mass_kg=round(lbm, 2),
        body_fat_pct=round(fat_pct, 1),
        water_pct=round(water_pct, 1),
        bone_mass_kg=round(bone, 2),
        muscle_mass_kg=round(muscle, 2),
    )

# Smart Scale Enhanced

Home-Assistant-Integration, die aus den Sensoren einer Personenwaage **Messungen pro Person**
macht: Zuordnung über das Gewicht, Körperwerte aus der Impedanz, eine Messungsliste pro Person
mit Löschen.

Gebaut für die eufy Smart Scale C20 mit dem Fork
[iDomi94/eufylife-ble-client](https://github.com/iDomi94/eufylife-ble-client) (Datenempfang),
funktioniert aber mit jeder Waage, die ein finales Gewicht als Sensor liefert.

## Einrichten

1. Installieren (HACS → Benutzerdefinierte Repositories →
   `https://github.com/iDomi94/smart-scale-enhanced`, Typ *Integration*, oder Ordner
   `custom_components/smart_scale_enhanced` nach `/config/custom_components/` kopieren), neu starten.
2. Geräte & Dienste → Integration hinzufügen → *Smart Scale Enhanced*:
   - **Gewichtssensor**: das *finale* Gewicht (bei der C20 `sensor.smart_scale_c20_weight`,
     nicht das Live-Gewicht)
   - **Impedanz** und **Puls**: optional; ohne Impedanz gibt es nur BMI, Grundumsatz,
     Viszeralfett
3. Konfigurieren → *Person hinzufügen*: Name, Größe, Geburtsdatum (`01.06.1990`), Geschlecht,
   aktuelles Gewicht. Dort auch bearbeiten, entfernen, Toleranz (±3 kg) und Sensoren ändern.
4. Optional pro Person: **Messungen ohne Impedanz ignorieren**. Dann zählen für diese Person
   nur Wägungen, bei denen die Waage auch die Impedanz gemessen hat (barfuß); Wägungen mit
   Socken werden verworfen (nicht gespeichert, kein Ereignis). Bei Kindern aus lassen, für sie
   misst die Waage meist keine Impedanz. Nicht zuordenbare Wägungen landen weiterhin unter
   *nicht zugeordnet*.

## Wie eine Messung entsteht

Jede Aktualisierung des Gewichtssensors (auch mit gleichem Wert, `state_reported`) startet bzw.
verlängert eine Wägung; 3 s nach der letzten ist sie fertig. Impedanz und Puls gehören dazu,
wenn ihre Sensoren **während der Wägung oder bis 5 s davor** gemeldet haben – ein alter Wert
einer früheren Wägung wird nicht übernommen. Dafür dürfen die Sensoren nur schreiben, wenn
die Waage einen Wert sendet, nicht bei jedem Paket. So macht es der eufylife_ble-Fork ab 2026.12.4.

**Wiederholungen:** Die Waage sendet ihre letzte Wägung etwa alle 30 s erneut. Der Fork
schreibt die Sensoren dabei jedes Mal mit denselben Werten neu, denn er kann eine Wiederholung
nicht von einer neuen Wägung mit gleichen Werten unterscheiden. Eine Wägung, deren Gewicht, Impedanz und Puls gleich
der zuletzt gespeicherten Messung sind, wird deshalb ignoriert. Zwei echte Wägungen mit exakt
gleichen Werten zählen dadurch als eine.

**Zuordnung:** an die Person, deren letzte Messung (oder Startgewicht) am nächsten liegt,
höchstens die Toleranz entfernt. Zwei Personen fast gleich nah (< 0,5 kg Unterschied) oder
niemand passend → *nicht zugeordnet*. Ein neues Startgewicht im Dialog startet das Lernen dort
neu.

## Entitäten

**Pro Person** (eigenes Gerät): Gewicht, Impedanz, Puls, BMI, Grundumsatz, Viszeralfett,
Körperfett, Körperwasser, fettfreie Masse, Muskelmasse, Knochenmasse, letzte Messung – immer
aus der neuesten Messung (Impedanz-Werte und Puls aus der neuesten Messung, die sie hatte).

**Messungsliste pro Person** (`todo.<person>_messungen`): neueste zuerst, mit Gewicht, Datum und
Körperwerten. **Eintrag löschen = Messung löschen**; die Sensoren springen auf die dann neueste
Messung. Bereits aufgezeichnete Werte im Verlauf/den Statistiken von HA bleiben davon unberührt.

**Nicht zugeordnete Messungen** (`todo.<waage>_nicht_zugeordnete_messungen`): ebenfalls
löschbar.

Gespeichert wird in `.storage/smart_scale_enhanced.<entry_id>` (bis 1000 Messungen pro Person).
Wird eine Person entfernt, werden ihre Messungen gelöscht.

## Ereignis `smart_scale_enhanced_measurement`

```yaml
weight_entity: sensor.smart_scale_c20_weight
measurement_id: 3f2a…
assignment: matched        # matched | no_match | ambiguous | no_persons
person: Ben                # None, wenn nicht zugeordnet
person_id: …
candidates: []             # bei ambiguous: die infrage kommenden Namen
weight: 77.95
impedance: 666.7
heart_rate: null
timestamp: "2026-12-18T07:00:00+00:00"
# nur bei matched: bmi, bmr, visceral_fat, lean_body_mass_kg, body_fat_pct,
# water_pct, bone_mass_kg, muscle_mass_kg
```

## Formeln

Die veröffentlichten Zepp-Life-/Xiaomi-Formeln aus
[dckiller51/bodymiscale](https://github.com/dckiller51/bodymiscale) (Apache-2.0), Standardmodus.
Die Formeln der Waagen-Hersteller sind nicht öffentlich – die Werte weichen von deren Apps ab
und taugen vor allem für den Verlauf.

## Tests

```bash
python3.14 -m venv .venv
.venv/bin/pip install pytest-homeassistant-custom-component
.venv/bin/python -m pytest -q -p no:homeassistant tests   # Logik, ohne HA
.venv/bin/python -m pytest -q tests_ha                     # Ende-zu-Ende mit HA-Core
```

`custom_components/__init__.py` gibt es nur für die Tests.

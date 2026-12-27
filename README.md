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
die Waage einen Wert sendet, nicht bei jedem Paket. So macht es der eufylife_ble-Fork ab 2026.12.5.

**Nachzügler:** Die Waage sendet die Impedanz etwa 4 s und den Puls etwa 15 s nach dem Gewicht.
Kommt innerhalb von 60 s dasselbe Gewicht noch einmal, gehört es zur selben Wägung: Neue Werte
ergänzen die vorhandene Messung (Ereignis `smart_scale_enhanced_measurement_updated` mit
derselben `measurement_id`), es entsteht keine zweite.

**Alte Werte:** Eine Impedanz, die sich seit der vorigen Wägung nicht geändert hat, gilt als alt
und wird verworfen, ein unveränderter Puls dann ebenso. Sonst bekäme eine Wägung mit Socken die
Körperwerte der Person davor.

**Wiederholungen:** Dasselbe Gewicht ohne neue Werte wird auch später ignoriert, ebenso eine
Wägung mit gleichem Gewicht, gleicher Impedanz und gleichem Puls wie die letzte (auch wenn diese
nicht gespeichert wurde). Zwei echte Wägungen mit exakt gleichen Werten zählen dadurch als eine.

**Zuordnung:** an die Person, deren letzte Messung (oder Startgewicht) am nächsten liegt,
höchstens die Toleranz entfernt. Zwei Personen fast gleich nah (< 0,5 kg Unterschied) oder
niemand passend → *nicht zugeordnet*. Ein neues Startgewicht im Dialog startet das Lernen dort
neu.

## Baby wiegen (Delta-Wägung)

Konfigurieren → *Baby hinzufügen* (sobald es eine Person gibt): Name, aktuelles Gewicht,
Gewichtsbereich (2–15 kg), Toleranz zum letzten Gewicht (±1 kg) und optional, wer das Baby trägt.

Dann wiegt sich jemand **einmal allein und einmal mit Baby**, Reihenfolge egal, höchstens
5 Minuten auseinander (in den Einstellungen änderbar). Passt die leichtere Wägung zu einer
tragenden Person und die Differenz zu Gewichtsbereich und Toleranz des Babys, bekommt das Baby
die Differenz als Messung.

- **Für die tragende Person wird nichts gespeichert** (sie ist dabei meist angezogen). Ist die
  erste Wägung schon gespeichert, wird sie beim Erkennen des Paars gelöscht; im Verlauf von HA
  bleibt sie sichtbar und ihr Ereignis ist schon gesendet. Das gilt auch für eine normale
  Wägung kurz davor: mit dem Baby dann länger als den maximalen Abstand warten.
- **Button „Baby wiegen“** (in den Einstellungen einschaltbar): Nach dem Drücken wird bis zur
  Baby-Messung, höchstens für den maximalen Abstand, gar nichts für Personen gespeichert.
  Wägungen ohne passendes Paar werden dann verworfen. Erkannt werden Babys auch ohne Button.
- **Zwillinge:** eine Wägung allein reicht für beide. Passen beide fast gleich gut
  (< 0,2 kg Unterschied), landet die Differenz unter *nicht zugeordnet*.
- Ein Baby hat Gewicht, Größe, Kopfumfang, letzte Messung und Messungsliste, aber keine
  Körperwerte: Die Formeln gelten für Erwachsene.
- Die Messfehler beider Wägungen addieren sich: gut für den Verlauf, nicht für Stillproben oder
  medizinische Entscheidungen.

## Manuelle Messungen

Die Aktion `smart_scale_enhanced.add_measurement` trägt Gewicht, Größe und/oder Kopfumfang von
Hand für eine Person oder ein Baby ein, zum Beispiel Werte vom Arzt:

```yaml
action: smart_scale_enhanced.add_measurement
data:
  device_id: <Gerät von Malte>
  timestamp: "2026-12-24 09:30:00"   # optional, sonst jetzt; ohne Zeitzone lokale Zeit
  weight_kg: 3.82
  height_cm: 53.5
  head_circumference_cm: 36.0
```

- Mindestens einer der drei Werte ist nötig. Die Messung gehört direkt zur gewählten Person,
  ohne Zuordnung über das Gewicht, Toleranz oder Impedanz.
- **Zurückdatieren** geht, ein Zeitpunkt in der Zukunft nicht. Die Sensoren zeigen immer den
  neuesten Wert; eine ältere Messung steht nur in der Liste.
- Ein manuelles Gewicht ist danach der Vergleichswert für die nächste Wägung, wenn es das
  neueste ist und nicht vor dem zuletzt gesetzten Startgewicht liegt.
- BMI und Körperwerte rechnen mit der zuletzt gemessenen Größe zum Zeitpunkt der Messung, sonst
  mit der Größe aus den Einstellungen.

## Entitäten

**Pro Person** (eigenes Gerät): Gewicht, Größe, Kopfumfang, Impedanz, Puls, BMI, Grundumsatz, Viszeralfett,
Körperfett, Körperwasser, fettfreie Masse, Muskelmasse, Knochenmasse, letzte Messung – immer
aus der neuesten Messung, die den Wert hat.

**Pro Baby** (eigenes Gerät): Gewicht, Größe, Kopfumfang, letzte Messung.

**Messungsliste pro Person und Baby** (`todo.<person>_messungen`): neueste zuerst, mit Gewicht, Datum und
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
assignment: matched        # matched | no_match | ambiguous | no_persons | delta (Baby) | manual
person: Ben                # None, wenn nicht zugeordnet
person_id: …
candidates: []             # bei ambiguous: die infrage kommenden Namen
weight: 77.95              # bei manual evtl. null
impedance: 666.7
heart_rate: null
timestamp: "2026-12-18T07:00:00+00:00"
# bei matched, und bei manual für Personen mit Gewicht: bmi, bmr, visceral_fat, lean_body_mass_kg, body_fat_pct,
# water_pct, bone_mass_kg, muscle_mass_kg
# nur bei Baby-Wägungen: carrier, carrier_id, weight_alone, weight_together
# nur bei manual: height_cm, head_circumference_cm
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

---
id: 8D-2026-003
date: 2026-01-22
part: M10 hex nut
defect: dimensional / thread out of spec
leading_signal: temp_c
root_cause_category: machine - coolant / thermal
detection_gap: go/no-go gauge checked hourly
---
# 8D-2026-003 - Tight threads on M10 hex nuts

**D1 Team:** Quality engineer (lead), maintenance (utilities), line supervisor.

**D2 Problem:** OEM reported nuts that would not start on the bolt by hand. 9 rejects in lot L301 (3,000 pcs), all from the afternoon shift.

**D3 Containment:** L300-L302 put on hold. A 100% go/no-go gauge check found 41 tight nuts, which were scrapped.

**D4 Root cause:** The coolant chiller on tapping line TP-1 failed partly. Coolant temperature rose about 8 C over 2 hours, which changed the thread size.
- 5-Why: tight thread -> undersize tap cut -> thermal growth of the tap and part -> coolant too warm -> chiller filter blocked, with no temperature alarm.
- Escape point: the hourly gauge check missed a gradual drift between checks.

**D5 Permanent corrective action:** Clean the chiller and replace the filter. Add a coolant temperature alarm.

**D6 Implementation and validation:** Coolant temperature held at +/- 1 C for 2 weeks. Zero tight threads.

**D7 Prevent recurrence:** Chiller filter added to the monthly PM. A temperature trend was added to the line dashboard.

**D8 Closure:** Closed after 30 days.

**Lesson:** A temperature drift explained a gradual dimensional drift. Vibration and current were normal.

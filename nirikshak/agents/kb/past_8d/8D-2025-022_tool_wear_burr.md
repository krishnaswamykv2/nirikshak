---
id: 8D-2025-022
date: 2025-08-06
part: M6 hex screw, cold-headed
defect: burr / scratch on head
leading_signal: current_a
root_cause_category: machine - tool wear
detection_gap: burr hidden under the head, not in the visual check view
---
# 8D-2025-022 - Burrs under the head of M6 hex screws

**D1 Team:** Quality engineer (lead), production engineer, tool room in-charge.

**D2 Problem:** OEM assembly line reported screws not seating flush. The cause was burrs under the head. 7 rejects in lot L208 (5,000 pcs).

**D3 Containment:** L207-L209 put on hold. A 100% check under the head with a magnifier found 23 parts with burrs, which were scrapped.

**D4 Root cause:** The heading punch on header H-1 was worn past its service life. The motor current on H-1 rose slowly over 2 shifts as the worn punch needed more force.
- 5-Why: burr -> excess material flow -> worn punch edge -> punch ran 40% past its rated stroke count -> no stroke counter on H-1.
- Escape point: the burr was under the head, outside the normal inspection view.

**D5 Permanent corrective action:** Replace the punch. Fit a stroke counter with an automatic stop at the rated life.

**D6 Implementation and validation:** 10,000 pcs checked with zero burrs. Motor current back to baseline.

**D7 Prevent recurrence:** Tool life limits added to all headers. A current-trend alarm was added. The inspection view now includes the underside of the head.

**D8 Closure:** Closed. Customer accepted with the updated control plan.

**Lesson:** A slow rise in current is an early sign of tool wear.

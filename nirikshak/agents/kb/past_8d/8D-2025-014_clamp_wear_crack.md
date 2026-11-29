---
id: 8D-2025-014
date: 2025-04-17
part: M8 flange bolt, rolled thread
defect: crack / thread damage
leading_signal: vib_rms
root_cause_category: machine - fixture wear
detection_gap: final visual inspection sampled 1 in 50
---
# 8D-2025-014 - Cracked threads on M8 flange bolts

**D1 Team:** Quality engineer (lead), line supervisor, maintenance technician, tool room in-charge.

**D2 Problem:** OEM receiving inspection found 4 bolts with cracks at the thread run-out in lot L112 (2,000 pcs). Parts were from the night shift on thread-rolling machine TR-2.

**D3 Containment:** Lot L112 and the next two lots (L113, L114) were put on hold at the warehouse and at the OEM. A 100% visual sort found 11 more cracked bolts. The sorted good stock was released with a "100% inspected" tag.

**D4 Root cause:** The fixture clamp on TR-2 had worn jaw inserts. The part sat loosely during rolling, which raised machine vibration. Maintenance logs showed spindle vibration rising for about 3 hours before the first crack was found.
- 5-Why: crack -> uneven rolling pressure -> part moving in fixture -> clamp jaws worn -> no wear check in the PM schedule.
- Escape point: sampling inspection (1 in 50) missed a defect rate of about 0.7%.

**D5 Permanent corrective action:** Replace the clamp jaw inserts. Add a vibration limit alarm on TR-2.

**D6 Implementation and validation:** New jaws fitted. Over 3 production runs (6,000 pcs) vibration stayed at baseline, with zero cracks.

**D7 Prevent recurrence:** Clamp jaw wear check added to the weekly PM checklist. The vibration alarm was copied to TR-1 and TR-3. The FMEA was updated (occurrence 6 -> 3).

**D8 Closure:** Closed after 30 days with no repeat. Team recognised at the monthly quality review.

**Lesson:** A rise in vibration came before the cracks. Watching the trend would have caught the problem about 3 hours earlier.

# Mythic+ Coaching Rubrics and Templates

Use these rubrics inside Step 2 and Step 3 of the coaching workflow. Skip sections whose required evidence is missing rather than inventing values.

## 1. Side-by-Side Reference Comparison Rubric

Normalize counts before diagnosing differences:

- Compute **CPM** = `total_casts / active_combat_minutes`.
- Compare the top 5 to 8 damaging abilities by: damage share (%), cast count / CPM, average hit, and crit or buffed-hit rate when available.
- Assign each material gap to one primary driver:
  - **(a) Cast volume / ABC:** Lower CPM, downtime, canceled casts, or dead time.
  - **(b) Buff, debuff, or proc uptime:** Lower aura uptime, clipped DoTs, or missed proc consumption.
  - **(c) Burst-window alignment:** Trinket, potion, racial, Bloodlust, or cooldown overlap mismatch.
  - **(d) Target count / route variance:** Different pull sizes or pack durations (tag explicitly as Route Variance, not player error).

Required table format:

| Ability | My CPM / Share | Ref CPM / Share | Likely Root Cause | Fix Priority |
| --- | --- | --- | --- | --- |

## 2. Cooldown, Hold, and Consumable Economy Rubric

Evaluate every major offensive CD, on-use trinket, racial, and combat potion across the run duration:

1. **Theoretical max uses vs. actual casts:** Estimate rough ceiling as `floor(key_duration / base_cd) + 1` adjusted for CDR talents or downtime (label as an estimate when CDR mechanics apply).
2. **Wasteful holds:** Flag ready windows longer than ~20 to 30 seconds without an obvious route justification (imminent boss pull, Lust sync, or lethal mechanic pause).
3. **Bad sends:** Flag major CDs pressed when enemies died too quickly to extract full value instead of rolling into the next meaningful pack or boss.
4. **Desyncs:** Flag stacked cooldown sets that drifted apart from trinkets, potions, procs, or Bloodlust.
5. **Defensive/utility tax:** Note preventable deaths and avoidable damage spikes that forced wasted globals or killed uptime.

Finish with one concrete dungeon-specific rule of thumb (for example: send CD A on Pull 1, hold briefly on Pull Y so it lands cleanly with Bloodlust on Boss 1).

## 3. Single-Pull / Boss Opener and GCD Audit Rubric

Apply whenever Events/Casts timeline data or a Cast Timeline screenshot is present:

1. **Opener (first 15 to 20 seconds):** Identify exact sequencing mistakes, clipped buffs/debuffs, wasted/capped primary or secondary resources and charges, and misordered potions/trinkets/CDs.
2. **GCD gaps (> ~1.7s):** Flag every gap beyond ~1.7 seconds outside forced downtime or immunity windows. Note the visible cause (movement, hesitation, utility, death) or mark cause as unknown if events lack movement/target data.
3. **Target priority and funneling:** Verify whether priority mobs or bosses received single-target focus/finishers during cleave windows rather than dying trash adds.
4. **Corrected sequence:** Provide the clean first 12 globals and 2 concrete habit cues to drill on a target dummy or next pull.

## 4. Next-Key Coaching Card Template

Keep the final card brutally concise (maximum 3 items):

### Next-Key Coaching Card: [Dungeon] ([Spec])

1. **[Highest-ROI Change]**
   - **Trigger:** When I see [condition / pull]...
   - **Habit:** Do [new action] instead of [old habit].
   - **Verify in WCL:** [Exact metric threshold or count to check next run]

2. **[Second Change]**
   - **Trigger:** ...
   - **Habit:** ...
   - **Verify in WCL:** ...

3. **[Third Change]** *(optional - only if clearly high ROI)*
   - **Trigger:** ...
   - **Habit:** ...
   - **Verify in WCL:** ...

- **Ignore for Now:** [1 lower-priority leak to defer until the top habits stick]

import json
from pathlib import Path

json_path = Path("output/phase_performance_forensics_Ey_SfwEZPR0.json")
data = json.loads(json_path.read_text(encoding="utf-8"))

events = data["all_recorded_events"]
gemini_events = [e for e in events if any(k in e["stage_name"].lower() for k in ["gemini", "profile", "browser", "upload", "prompt insertion", "generation", "download", "thread"])]

print(f"Total events recorded: {len(events)}")
print(f"Gemini related events: {len(gemini_events)}")

# Inspect attempts
attempts = []
curr_attempt = []
for e in gemini_events:
    if "Gemini Single Attempt Execution" in e["stage_name"] and curr_attempt:
        attempts.append(curr_attempt)
        curr_attempt = [e]
    else:
        curr_attempt.append(e)
if curr_attempt:
    attempts.append(curr_attempt)

print(f"Number of detected single attempt execution blocks: {len(attempts)}")

for idx, att in enumerate(attempts, start=1):
    print(f"\n=================== ATTEMPT BLOCK {idx} ({len(att)} events) ===================")
    att_start = att[0]["start_offset_s"]
    att_dur = att[0]["duration_seconds"]
    print(f"Top-level duration: {att_dur:.2f}s (Start offset: {att_start:.2f}s, End offset: {att_start+att_dur:.2f}s)")
    for ev in att[:25]:
        print(f"  [{ev['start_offset_s']:7.2f}s | {ev['duration_seconds']:7.2f}s] {ev['stage_name']}")
    if len(att) > 25:
        print(f"  ... ({len(att) - 25} more events)")
        for ev in att[-5:]:
            print(f"  [{ev['start_offset_s']:7.2f}s | {ev['duration_seconds']:7.2f}s] {ev['stage_name']}")

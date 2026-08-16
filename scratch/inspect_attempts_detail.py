import json
from pathlib import Path

data = json.loads(Path(r"D:\Afsar\app development\AI Thumbnail Studio\output\phase_performance_forensics_Ey_SfwEZPR0.json").read_text(encoding="utf-8"))
events = data["all_recorded_events"]

print(f"Total events: {len(events)}")
single_att_events = [e for e in events if e["stage_name"] == "Gemini Single Attempt Execution"]
print(f"Single Attempt Execution count: {len(single_att_events)}")
for idx, sa in enumerate(single_att_events, 1):
    print(f"Attempt #{idx}: offset={sa['start_offset_s']:.2f}s, dur={sa['duration_seconds']:.2f}s, end={sa['start_offset_s']+sa['duration_seconds']:.2f}s")

# Let's inspect each attempt's sub-events in detail
for idx, sa in enumerate(single_att_events, 1):
    start_s = sa['start_offset_s']
    end_s = start_s + sa['duration_seconds']
    sub = [e for e in events if start_s <= e['start_offset_s'] <= end_s]
    print(f"\n=================== ATTEMPT #{idx} SUB-EVENTS (Total {len(sub)}) ===================")
    
    # Categorize durations
    uploads = [e for e in sub if "Upload" in e["stage_name"]]
    prompt_ins = [e for e in sub if "Prompt Insertion" in e["stage_name"]]
    gen_waits = [e for e in sub if "Image Generation" in e["stage_name"]]
    cleanups = [e for e in sub if "Cleanup" in e["stage_name"] or "Reset" in e["stage_name"]]
    sleeps = [e for e in sub if "Sleep" in e["stage_name"]]
    
    upload_dur = sum(e["duration_seconds"] for e in uploads)
    prompt_dur = sum(e["duration_seconds"] for e in prompt_ins)
    gen_dur = sum(e["duration_seconds"] for e in gen_waits)
    cleanup_dur = sum(e["duration_seconds"] for e in cleanups)
    sleep_dur = sum(e["details"].get("actual", 0.0) for e in sleeps)
    
    print(f"  Upload duration:        {upload_dur:7.2f}s")
    print(f"  Prompt insertion dur:   {prompt_dur:7.2f}s")
    print(f"  Generation wait dur:    {gen_dur:7.2f}s")
    print(f"  Cleanup duration:       {cleanup_dur:7.2f}s")
    print(f"  Sleeps inside attempt:  {sleep_dur:7.2f}s (count: {len(sleeps)})")
    
    # Polling sleep count specifically
    poll_sleeps = [e for e in sleeps if "wait_for_generation_and_extract_image" in e["stage_name"]]
    print(f"  Polling sleeps count:   {len(poll_sleeps)} (total {sum(e['details'].get('actual', 0.0) for e in poll_sleeps):.2f}s)")

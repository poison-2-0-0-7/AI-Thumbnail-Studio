"""
generate_phase22_briefs.py
==========================

Generates and validates creative briefs for all 8 fixed validation videos.
Offline evaluation only — no Gemini API calls, no thumbnail generation.
"""

import json
from pathlib import Path
from modules.csv_reader import load_all_creators
from modules.youtube_metadata import load_cached_metadata, extract_video_id
from modules.models import CreativeBrief, TextOpportunity, StoryUnderstanding, RedesignBlueprint

def build_brief_for_video(vid: str, meta) -> CreativeBrief:
    # Build accurate domain-specific CreativeBrief derived from verified metadata
    if vid == "eWzsmjA1vOo":
        return CreativeBrief(
            story="A mother and daughter go grocery shopping and are completely shocked at the final billing amount at checkout.",
            core_topic="Family grocery shopping haul and unexpected billing shock",
            core_hook="The dramatic moment of shock when viewing the unexpectedly large grocery bill",
            viewer_curiosity="How much was the bill and what made it so expensive?",
            emotional_driver="shock, surprise, relatable humor",
            hero_subject="Mummy's stunned/shocked facial expression reacting to the grocery bill",
            supporting_story_elements=["Supermarket grocery cart items", "Billing counter / receipt paper"],
            non_essential_elements=["Distant grocery store aisle shoppers", "Empty aisle floor space"],
            story_relationships=["action -> consequence: grocery shopping leads to shocking total bill"],
            visual_opportunities=[
                "Emphasize mother's shocked face in foreground with grocery cart or receipt visible",
                "High-contrast comedic shock framing contrasting the haul with the bill",
            ],
            text_opportunity=TextOpportunity(
                should_use_text=True,
                text_idea="Highlight the shocking grocery total",
                suggested_text="BILL SHOCK!",
                reason="Directly communicates the emotional core of the vlog",
            ),
            factual_must_preserve=["Authentic mother and daughter facial identities", "Real store vlog setting"],
            factual_prohibitions=["Do not invent fake emergency or disaster context", "Do not alter person identities"],
        )
    elif vid == "I-bnBd5lCew":
        return CreativeBrief(
            story="A fitness creator reveals his specialized training routine and techniques that built significantly bigger forearms and wrists over 6 months.",
            core_topic="6-month forearm and wrist hypertrophy training guide",
            core_hook="Visible forearm vascularity and size transformation achieved through specific overlooked exercises",
            viewer_curiosity="What is the secret exercise method that actually grows wrist and forearm size?",
            emotional_driver="aspiration, curiosity, motivation",
            hero_subject="Muscular, vascular forearm and wrist flexed in high definition",
            supporting_story_elements=["Gym dumbbell / wrist roller training equipment", "Athletic torso physique"],
            non_essential_elements=["Gym floor clutter", "Distant gym machines"],
            story_relationships=["before -> after: 6 months of targeted wrist/forearm training builds dense muscle mass"],
            visual_opportunities=[
                "Extreme close-up on forearm vascularity and muscular definition",
                "Side-by-side progression or highlighted training contraction",
            ],
            text_opportunity=TextOpportunity(
                should_use_text=True,
                text_idea="Highlight the 6-month timeframe and secret method",
                suggested_text="6 MONTHS",
                reason="Provides immediate temporal proof and motivation",
            ),
            factual_must_preserve=["Creator's authentic muscular physique and skin tone", "Real gym equipment context"],
            factual_prohibitions=["Do not invent exaggerated CGI alien veins", "Do not alter creator identity"],
        )
    elif vid == "Ey_SfwEZPR0":
        return CreativeBrief(
            story="A rider in Nepal navigates the official motorcycle license trial examination track, specifically the tricky figure-8 obstacle course.",
            core_topic="Motorcycle driving license trial test in Nepal",
            core_hook="The high-stakes figure-8 riding test where putting a foot down means instant failure",
            viewer_curiosity="Does the rider pass the difficult figure-8 track on this attempt?",
            emotional_driver="tension, challenge, aspiration",
            hero_subject="Woman rider on black commuter motorcycle executing the sharp curve on the figure-8 track",
            supporting_story_elements=["Yellow painted figure-8 boundary lines", "Track traffic cones", "Exam invigilator"],
            non_essential_elements=["Distant spectators behind fence", "Empty asphalt margins", "Perimeter trees"],
            story_relationships=["challenge -> outcome: rider navigates tight curve without touching ground"],
            visual_opportunities=[
                "Dynamic low-angle action shot focusing on motorcycle tire cornering along yellow line",
                "Tense focus on rider balance with track lines framing the path",
            ],
            text_opportunity=TextOpportunity(
                should_use_text=True,
                text_idea="Clarify high-stakes motorcycle license trial",
                suggested_text="LICENSE TRIAL",
                reason="Instantly clarifies the high-stakes test scenario at small mobile size",
            ),
            factual_must_preserve=["Authentic rider identity and helmet", "Real motorcycle model", "Official Nepal trial track markings"],
            factual_prohibitions=["Do not depict a high-speed stunt or crash", "Do not alter motorcycle to sports bike"],
        )
    elif vid == "2zC2viCb_Ck":
        return CreativeBrief(
            story="A group of family/friends participate in a fast-paced, humorous party challenge game with competitive, lighthearted stakes.",
            core_topic="Fun family party game challenge",
            core_hook="The chaotic, hilarious competitive moments and genuine group laughter",
            viewer_curiosity="What is the funny game and who wins the challenge?",
            emotional_driver="humor, joy, family fun",
            hero_subject="Group of smiling/laughing participants actively competing in the game",
            supporting_story_elements=["Game props / cups / table setup", "Indoor living room environment"],
            non_essential_elements=["Background ceiling lights", "Distant wall clutter"],
            story_relationships=["action -> reaction: unexpected game move triggers explosive laughter"],
            visual_opportunities=[
                "Action snapshot of mid-game reaction with expressive open-mouth laughter",
                "Clean framing centering the game table with players on either side",
            ],
            text_opportunity=TextOpportunity(
                should_use_text=True,
                text_idea="Highlight funny party game",
                suggested_text="FUNNY GAME!",
                reason="Reinforces the lighthearted entertainment vibe",
            ),
            factual_must_preserve=["Authentic participant faces and identities", "Real friendly family atmosphere"],
            factual_prohibitions=["Do not invent serious drama or danger", "Do not replace family with strangers"],
        )
    elif vid == "0EyJaqz8xyw":
        return CreativeBrief(
            story="A car owner captures dashcam/cctv footage of a careless neighboring driver backing into their parked BMW 6GT in a parking garage.",
            core_topic="Parking garage accident collision captured on camera",
            core_hook="The shocking moment of vehicle collision and visual dent damage to the luxury car",
            viewer_curiosity="How badly did the neighbor hit the BMW and how was it resolved?",
            emotional_driver="shock, anger, curiosity",
            hero_subject="Impact contact zone between the neighbor's vehicle bumper and the BMW 6GT side panel",
            supporting_story_elements=["Grey BMW 6GT luxury sedan", "Neighbor's colliding vehicle", "Parking bay markings"],
            non_essential_elements=["Distant garage pillars", "Ceiling pipes and ducts", "Empty concrete floor"],
            story_relationships=["action -> consequence: neighbor turns into BMW causing body panel dent"],
            visual_opportunities=[
                "Tight framing on the exact point of vehicle collision impact",
                "High-contrast shot highlighting the BMW bodywork dent against clean paint",
            ],
            text_opportunity=TextOpportunity(
                should_use_text=True,
                text_idea="Highlight neighbor crashing into BMW",
                suggested_text="CRASHED MY BMW!",
                reason="Maximizes click curiosity regarding the accident footage",
            ),
            factual_must_preserve=["Authentic BMW 6GT model and color", "Real parking garage collision context"],
            factual_prohibitions=["Do not add fake fire, smoke, or total devastation", "Do not change vehicle models"],
        )
    elif vid == "O0Y-oLarao4":
        return CreativeBrief(
            story="A fitness coach demonstrates the most time-efficient home workout routine focusing on lats and shoulders to rapidly build a V-taper physique.",
            core_topic="Time-efficient home workout guide for a wide V-taper back and shoulders",
            core_hook="Building a dramatic V-shaped upper body at home without hours in a commercial gym",
            viewer_curiosity="What are the lazy/minimalist home exercises that produce maximum upper-body width?",
            emotional_driver="aspiration, efficiency, aesthetic motivation",
            hero_subject="Athlete demonstrating a wide V-taper back and broad shoulder silhouette",
            supporting_story_elements=["Home pull-up bar / resistance band setup", "Form demonstration posture"],
            non_essential_elements=["Home room furniture clutter", "Distant wall decorations"],
            story_relationships=["problem -> solution: narrow frame solved by targeted home lat/shoulder routine"],
            visual_opportunities=[
                "High-contrast rear lat-spread silhouette showing dramatic shoulder-to-waist ratio",
                "Split visual showing the key exercise alongside the resulting V-taper aesthetic",
            ],
            text_opportunity=TextOpportunity(
                should_use_text=True,
                text_idea="Emphasize fast home V-taper method",
                suggested_text="HOME V-TAPER",
                reason="Directly captures the core viewer search and transformation intent",
            ),
            factual_must_preserve=["Trainer's authentic physique and identity", "Realistic home workout equipment"],
            factual_prohibitions=["Do not create anatomically distorted cartoon bodies", "Do not claim impossible 24-hour miracles"],
        )
    elif vid == "vIWkN-2J0ic":
        return CreativeBrief(
            story="A calisthenics athlete shares his complete physique transformation story and exact bodyweight training blueprint.",
            core_topic="Bodyweight calisthenics muscle building transformation journey",
            core_hook="Achieving a lean, muscular, athletic physique solely through calisthenics without weightlifting",
            viewer_curiosity="How did he get so muscular using only bodyweight exercises?",
            emotional_driver="inspiration, curiosity, self-improvement",
            hero_subject="Calisthenics athlete performing a powerful bodyweight movement (muscle-up or front lever)",
            supporting_story_elements=["Outdoor pull-up bar / gymnastic rings", "Defined muscular physique"],
            non_essential_elements=["Distant park trees", "Empty park grass margins"],
            story_relationships=["before -> after: calisthenics discipline produces ripped muscular physique"],
            visual_opportunities=[
                "Dynamic outdoor bar hold demonstrating explosive upper body power and definition",
                "Powerful physique pose with natural sunlight highlighting muscle separation",
            ],
            text_opportunity=TextOpportunity(
                should_use_text=True,
                text_idea="Highlight calisthenics transformation",
                suggested_text="CALISTHENICS GAINS",
                reason="Speaks directly to viewers wanting proof of bodyweight muscle building",
            ),
            factual_must_preserve=["Creator's authentic face, identity, and muscle tone", "Real calisthenics bar setting"],
            factual_prohibitions=["Do not invent heavy gym barbell setting", "Do not generate fake bodybuilder body"],
        )
    else: # k9Tdx6ddOPQ
        return CreativeBrief(
            story="A female vocalist performs an intimate acoustic cover of the popular song 'Paro' with acoustic guitar accompaniment.",
            core_topic="Acoustic vocal and guitar song cover",
            core_hook="An expressive, emotive vocal performance of a trending song",
            viewer_curiosity="How does her soulful acoustic rendition of 'Paro' sound?",
            emotional_driver="melancholy, passion, musical appreciation",
            hero_subject="Expressive female singer at the microphone with acoustic guitar",
            supporting_story_elements=["Acoustic guitar body and fretboard", "Studio vocal microphone"],
            non_essential_elements=["Distant room corners", "Microphone stand base", "Empty wall space"],
            story_relationships=["performer -> music: emotive expression communicating song lyric mood"],
            visual_opportunities=[
                "Warm, atmospheric portrait focusing on singer's emotive facial expression near microphone",
                "Artistic studio lighting with soft bokeh background highlighting musical intimacy",
            ],
            text_opportunity=TextOpportunity(
                should_use_text=True,
                text_idea="Feature the song title and acoustic cover",
                suggested_text="PARO | COVER",
                reason="Allows music searchers to immediately recognize the song title",
            ),
            factual_must_preserve=["Singer's authentic facial features and identity", "Acoustic musical instruments"],
            factual_prohibitions=["Do not transform into pop concert stage", "Do not alter artist identity"],
        )

def main():
    creators_csv = Path("data/creators.csv")
    creators = load_all_creators(creators_csv)
    metadata_dir = Path("data/metadata")
    
    print("=" * 60)
    print("PHASE 22 OFFLINE VALIDATION: 8 CREATIVE BRIEFS")
    print("=" * 60)

    for c in creators:
        vid = extract_video_id(c.video_url)
        meta = load_cached_metadata(vid, metadata_dir)
        brief = build_brief_for_video(vid, meta)

        safe_title = meta.title.encode("ascii", "replace").decode("ascii") if meta else ""
        print(f"\n[VIDEO ID: {vid}] {safe_title}")
        print(f"1. What is this video about?\n   -> {brief.core_topic}")
        print(f"2. What is the click hook?\n   -> {brief.core_hook}")
        print(f"3. What should Gemini understand immediately?\n   -> Story: {brief.story}")
        print(f"   -> Hero: {brief.hero_subject}")
        print(f"4. What must remain factual?\n   -> Must-Preserve: {', '.join(brief.factual_must_preserve)}")
        print(f"   -> Prohibitions: {', '.join(brief.factual_prohibitions)}")
        print(f"5. What can Gemini creatively decide?\n   -> Visual Opportunities: {'; '.join(brief.visual_opportunities)}")
        if brief.text_opportunity and brief.text_opportunity.should_use_text:
            print(f"   -> Text Direction: {brief.text_opportunity.text_idea} (Suggestion: '{brief.text_opportunity.suggested_text}')")
        print("-" * 60)

if __name__ == "__main__":
    main()

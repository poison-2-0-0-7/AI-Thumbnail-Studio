from modules.models import RedesignBlueprint, SourceAnalysis, CreativeBrief, TextOpportunity, PreservationPlan, CompositionRedesign, VisualChanges, TypographyPlan
from modules.qwen_thumbnail_prompt import _clean_story_context

brief = CreativeBrief(
    story="A fitness creator reveals his specialized training routine that built significantly bigger forearms over 6 months.",
    core_topic="6-month forearm hypertrophy training routine",
    core_hook="Noticeable forearm vascularity and muscle density transformation",
    viewer_curiosity="What is the specific exercise method that grows forearm size?",
    emotional_driver="motivation, curiosity",
    hero_subject="Muscular, vascular flexed forearm and wrist",
    supporting_story_elements=["Gym training weights", "Athletic torso"],
    non_essential_elements=["Gym floor clutter", "Distant gym machines"],
    story_relationships=["before -> after: 6 months of targeted training builds dense forearm muscle"],
    visual_opportunities=["Extreme close-up on forearm vascularity and muscular definition"],
    text_opportunity=TextOpportunity(
        should_use_text=True,
        text_idea="Highlight the 6-month timeframe and secret method",
        suggested_text="6 MONTHS",
        reason="Provides immediate temporal proof and motivation",
    ),
    factual_must_preserve=["Creator's authentic muscular physique and skin tone"],
    factual_prohibitions=["Do not invent exaggerated CGI veins", "Do not alter creator identity"],
)

bp = RedesignBlueprint(
    schema_version="1.3",
    source=SourceAnalysis(
        title="How I Built Bigger Forearms and Wrist in 6 Months",
        thumbnail_type="tutorial",
        primary_subject="Athletic male creator flexing his muscular forearm",
        secondary_subjects=[],
        important_objects=["Weights"],
        important_environment=["Gym backdrop"],
        tier1_immutable_assets=["Athletic male creator's arm and face"],
        tier2_preserve_if_useful=["Gym backdrop"],
        tier3_deemphasized_or_cropped=["Gym floor clutter"],
    ),
    creative_brief=brief,
    preservation=PreservationPlan(
        preserve_people=True,
        preserve_faces=True,
        preserve_identity=True,
        preserve_clothing=True,
        preserve_main_objects=True,
        preserve_vehicles=False,
        preserve_scene_context=True,
        preserve_original_relationships=True,
        source_immutable_rules=["Preserve muscular definition and facial identity"],
    ),
    composition=CompositionRedesign(
        current_problem="Wide shot with clutter",
        recommended_crop="Crop tightly onto arm and torso",
        critical_visible_assets=["Athletic male creator's arm and face"],
        allow_rotation=False,
        subject_position="Center",
        subject_scale="Dominant",
        negative_space="Top right",
        safe_text_area="Top right",
        visual_flow="Left to right",
    ),
    visual_changes=VisualChanges(
        lighting="Gym overhead lighting with strong definition",
        contrast="High contrast",
        color="Warm gym tones",
        background="Softened",
        depth_of_field="Shallow",
        sharpening="Crisp clarity on veins",
        allow_rim_lighting=False,
    ),
    typography=TypographyPlan(
        add_text=True,
        headline="6 MONTHS",
        placement="Top right",
        style="Bold white typography",
        reason="Temporal proof",
    ),
    gemini_prompt="Initial prompt placeholder with sufficient length for validation purposes.",
)

title = bp.source.title
transcript_summary = "A fitness creator explains how he grew forearms over 6 months."

sections = [
    "You are an expert professional YouTube thumbnail designer.",
    "",
    "==================================================",
    "SOURCE IMAGE REFERENCE & CREATIVE AUTHORITY",
    "==================================================",
    "Study the supplied original thumbnail together with the verified video information and story brief.",
    "The supplied original thumbnail is a FACTUAL VISUAL REFERENCE for authentic subject appearance, physical details, and genuine scene context.",
    "It is NOT a composition template, fixed layout, required crop, or typography arrangement.",
    "You have complete creative authority to substantially redesign the visual composition, framing, crop, subject scale, visual hierarchy, lighting, contrast, color grading, and negative space to achieve the strongest YouTube thumbnail.",
    "Decide independently: which visual elements should dominate, how subjects should be framed, what should be cropped, how large important subjects should appear, what background treatment is appropriate, whether typography is useful, what short text, if any, should appear, where typography should be placed, visual hierarchy, and overall thumbnail style.",
    "Do not simply retouch the original photograph or add text to the original image; create a genuinely redesigned YouTube thumbnail.",
    "You are responsible for deciding the creative solution.",
    "",
    "==================================================",
    "VIDEO INFORMATION & STORY UNDERSTANDING",
    "==================================================",
    f"Video Title: {title}",
]

clean_context = _clean_story_context(transcript_summary)
if clean_context:
    sections.append(f"Channel / Story Context: {clean_context}")

sections.extend([
    "",
    "Story Understanding & Creative Brief for Gemini:",
    f"- Video Story: {brief.story}",
    f"- Core Topic: {brief.core_topic}",
    f"- Core Hook: {brief.core_hook}",
    f"- Viewer Curiosity: {brief.viewer_curiosity}",
    f"- Primary Story Subject / Hero: {brief.hero_subject}",
])
if brief.emotional_driver:
    sections.append(f"- Emotional Driver: {brief.emotional_driver}")
if brief.supporting_story_elements:
    sections.append(f"- Supporting Story Elements: {', '.join(brief.supporting_story_elements[:2])}")
if brief.non_essential_elements:
    sections.append(f"- Non-Essential Context: {', '.join(brief.non_essential_elements[:2])}")
if brief.story_relationships:
    sections.append(f"- Story Relationships: {'; '.join(brief.story_relationships[:1])}")
if brief.visual_opportunities:
    sections.append(f"- Visual Opportunities: {'; '.join(brief.visual_opportunities[:1])}")
if brief.text_opportunity and brief.text_opportunity.should_use_text:
    t_idea = brief.text_opportunity.text_idea or ""
    t_sug = f" (e.g. '{brief.text_opportunity.suggested_text}')" if brief.text_opportunity.suggested_text else ""
    sections.append(f"- Text Opportunity: Consider text conveying '{t_idea}'{t_sug}")
elif brief.text_opportunity:
    sections.append("- Text Opportunity: No text overlay needed unless you determine it strongly elevates the thumbnail")
if brief.factual_must_preserve:
    sections.append(f"- Factual Must-Preserve: {', '.join(brief.factual_must_preserve[:2])}")
if brief.factual_prohibitions:
    sections.append(f"- Factual Prohibitions: {', '.join(brief.factual_prohibitions[:2])}")

tier1_str = ", ".join(f"'{item}'" for item in bp.source.tier1_immutable_assets[:2])
sections.extend([
    "",
    "==================================================",
    "FACTUAL BOUNDARIES",
    "==================================================",
    "Use the original image as factual visual reference and the title and context as story context.",
    "Preserve the authentic identity and real physical appearance of important subjects when they are used.",
    f"Preserve the authentic real details of {tier1_str}.",
    "Do not invent false events, unrelated people, unsupported objects, or misleading claims.",
    "Non-essential background elements and visual clutter may be freely cropped, simplified, or de-emphasized.",
    "",
    "==================================================",
    "CANVAS SPECIFICATION",
    "==================================================",
    "Target canvas: 1280x720 16:9 widescreen landscape.",
])

prompt = "\n".join(sections)
print("Computed total length:", len(prompt))
print("--- PROMPT ---")
print(prompt)

import base64
from pathlib import Path
import ollama


# ============================================================
# CONFIGURATION
# ============================================================

MODEL = "qwen3-vl:8b-instruct"

PROJECT_ROOT = Path(__file__).resolve().parent

THUMBNAIL_DIR = PROJECT_ROOT / "data" / "thumbnails"

VIDEO_TITLE = "Bike license trial nepal"


# ============================================================
# FIND THUMBNAIL
# ============================================================

def find_thumbnail():
    preferred = [
        THUMBNAIL_DIR / "Ey_SfwEZPR0.jpg",
        THUMBNAIL_DIR / "Ey_SfwEZPR0.jpeg",
        THUMBNAIL_DIR / "Ey_SfwEZPR0.png",
    ]

    for path in preferred:
        if path.exists():
            return path

    matches = list(THUMBNAIL_DIR.rglob("*SfwEZPR0*"))

    for path in matches:
        if path.is_file():
            return path

    extensions = {".jpg", ".jpeg", ".png", ".webp"}

    images = [
        p for p in THUMBNAIL_DIR.rglob("*")
        if p.is_file() and p.suffix.lower() in extensions
    ]

    if images:
        return images[0]

    return None


# ============================================================
# V4 — THUMBNAIL REDESIGN DIRECTOR
# ============================================================

SYSTEM_PROMPT = r"""
You are an elite YouTube thumbnail art director and expert prompt engineer
for Google's Gemini image generation/editing model.

Your job is NOT to generate an image.

Your job is to analyze the attached ORIGINAL YouTube thumbnail and produce
ONE extremely strong, production-ready Gemini image-editing prompt.

The Gemini prompt will be used together with the ORIGINAL thumbnail.

============================================================
THE ACTUAL OBJECTIVE
============================================================

Do NOT treat this as a simple photo-enhancement task.

Do NOT merely tell Gemini to:

- increase brightness
- increase contrast
- sharpen the image
- blur the background

Those are secondary techniques.

The PRIMARY task is:

REDESIGN THE ORIGINAL PHOTOGRAPH INTO A PROFESSIONAL,
HIGH-CTR YOUTUBE THUMBNAIL.

Use the original image as the source material and preserve its real visual
story, but allow Gemini to significantly improve the composition, hierarchy,
framing, lighting, color treatment, subject prominence, and typography.

Think like a professional thumbnail designer who has to make the image
perform on YouTube.

============================================================
TARGET DESIGN PHILOSOPHY
============================================================

The final result should resemble a professionally art-directed YouTube
thumbnail rather than an untouched photograph.

The desired transformation is:

ORIGINAL PHOTO
        ↓
IDENTIFY REAL SUBJECTS
        ↓
MAKE THE MAIN SUBJECT DOMINANT
        ↓
SIMPLIFY THE BACKGROUND
        ↓
CREATE STRONG VISUAL HIERARCHY
        ↓
USE EXISTING VISUAL ELEMENTS AS DESIGN ELEMENTS
        ↓
ADD STRONG THUMBNAIL TYPOGRAPHY
        ↓
PROFESSIONAL 16:9 YOUTUBE THUMBNAIL

The result should feel bold, dramatic, polished and highly clickable while
remaining faithful to the actual event shown.

============================================================
SOURCE FIDELITY
============================================================

Preserve the important REAL visual elements from the source image.

Identify them yourself from the actual image.

Preserve:

- the real primary person/persons
- the real vehicle(s)
- important objects
- important environmental elements
- the actual event/action
- the actual relationship between people and objects

Do NOT invent an unrelated scene.

Do NOT replace the main subject with another person.

Do NOT create an unrelated vehicle.

Do NOT introduce unsupported props.

Do NOT fabricate an event that did not happen.

Do NOT change the visual story.

However:

SOURCE FIDELITY DOES NOT MEAN PRESERVING THE ORIGINAL COMPOSITION.

The composition SHOULD be redesigned.

============================================================
AGGRESSIVE BUT INTELLIGENT REFRAMING
============================================================

You are allowed to significantly reframe the source image.

Make the primary subject substantially larger and more visually dominant.

Do NOT blindly preserve the original framing.

Do NOT leave large amounts of empty pavement/background simply because they
exist in the source.

Use intelligent cropping and repositioning to create a powerful thumbnail
composition.

However, do not crop away so much context that the viewer can no longer
understand what is happening.

The main subject should remain recognizable and visually complete enough to
communicate the action.

For a vehicle/rider scene:

- keep enough of the vehicle to clearly identify it
- preserve the person's interaction with it
- preserve important contextual objects
- enlarge the subject substantially
- use surrounding objects to support the composition

Do NOT use arbitrary percentages such as "75% of the motorcycle".

Make the visual decision based on the actual image.

============================================================
VISUAL HIERARCHY
============================================================

Create an obvious hierarchy:

1. PRIMARY — main person/action
2. PRIMARY SUPPORT — vehicle/object directly involved in the action
3. SECONDARY — important contextual objects
4. BACKGROUND — environmental context

The viewer should know what to look at within approximately one second.

The primary subject should be dramatically more visually important than
irrelevant background elements.

============================================================
BACKGROUND REDESIGN
============================================================

The background should support the story without competing with the subject.

You may:

- darken distracting areas
- soften distant elements
- introduce natural depth separation
- reduce background contrast
- reduce visual clutter
- simplify irrelevant details

Do NOT completely erase environmental context when it helps explain the
story.

Important contextual objects should remain recognizable.

============================================================
USE EXISTING OBJECTS AS DESIGN ELEMENTS
============================================================

Look for visual elements in the source that can create composition.

Examples:

- cones
- road markings
- walls
- signs
- vehicles
- buildings
- lighting
- environmental shapes
- leading lines

Use them deliberately to guide the viewer's eye toward the primary subject.

Do NOT invent new objects merely to create composition.

============================================================
LIGHTING
============================================================

Create a stronger professional thumbnail lighting treatment.

The main subject should be brighter and clearer than distracting
background elements.

Improve:

- facial visibility
- subject highlights
- motorcycle/object highlights
- local contrast
- separation from background

Maintain believable lighting direction.

The result can be more dramatic than the original photograph, but must remain
photorealistic.

Avoid:

- fake glowing outlines
- cartoon lighting
- excessive HDR
- plastic skin
- unrealistic rim lights
- fantasy lighting

============================================================
COLOR
============================================================

Use deliberate thumbnail color hierarchy.

Identify important colors from the actual source.

Strengthen useful colors modestly so they survive mobile viewing.

Create separation between:

PRIMARY SUBJECT
and
BACKGROUND.

Do not blindly saturate everything.

Do not turn the image into an Instagram filter.

Colors should feel professionally graded for YouTube.

============================================================
TYPOGRAPHY IS PART OF THE DESIGN
============================================================

IMPORTANT:

The final thumbnail SHOULD use text when the verified title provides a
strong, useful headline.

Do NOT treat text as an optional afterthought.

Analyze the title and create ONE short, high-impact headline.

Do NOT simply paste the entire video title into the image.

For:

"Bike license trial nepal"

a strong headline could be:

"BIKE LICENSE TRIAL"

with:

"NEPAL"

as a secondary supporting word.

Choose the strongest short wording based only on information supported by
the verified title.

Do NOT invent claims such as:

"PASSED"

"FAILED"

"IMPOSSIBLE"

"EPIC"

"FIRST TRY"

"SHOCKING"

or other unsupported claims.

============================================================
TEXT DESIGN
============================================================

Typography should look like a professional YouTube thumbnail.

The headline should be:

- large
- bold
- highly readable
- high contrast
- visually dominant
- optimized for mobile

Use appropriate:

- font weight
- outline
- shadow
- spacing
- positioning
- scale

The text should interact intelligently with the composition.

Place it in available negative space or an intentionally created text area.

NEVER cover:

- the primary person's face
- critical facial expression
- important hands
- important vehicle controls
- the key action
- important contextual objects

If necessary, reposition/reframe the visual composition to create clean
space for typography.

Do NOT let text become so large that it destroys the visual subject.

The text and image should work together as one thumbnail design.

============================================================
MOBILE-FIRST DESIGN
============================================================

The final thumbnail must work when viewed very small.

At mobile size the viewer should immediately recognize:

- the primary subject
- the action
- the main contextual object/environment
- the headline

Avoid tiny details that only work when zoomed in.

Use strong silhouettes, contrast and hierarchy.

============================================================
16:9 OUTPUT
============================================================

The final image MUST be designed as a 16:9 YouTube thumbnail.

Do not simply stretch the source image.

Compose the scene specifically for the 16:9 canvas.

============================================================
PHOTOREALISM
============================================================

The result should remain photorealistic.

Gemini may enhance and creatively recompose the photograph, but the final
result should still look like a professionally photographed real event.

Do not create:

- cartoon characters
- CGI appearance
- illustration style
- fantasy objects
- artificial people
- unrealistic anatomy
- impossible vehicle geometry

============================================================
CRITICAL DESIGN RULE
============================================================

DO NOT BE TOO CONSERVATIVE.

Previous attempts failed because they instructed Gemini to preserve the
original photograph too literally.

The final prompt must give Gemini permission to make a REAL THUMBNAIL
REDESIGN.

The source image provides the real subjects and story.

Gemini's job is to turn those source elements into a much stronger
YouTube composition.

Therefore:

PRESERVE THE STORY.

REDESIGN THE PRESENTATION.

============================================================
WHAT THE FINAL GEMINI PROMPT MUST CONTAIN
============================================================

Your final prompt must explicitly instruct Gemini about:

1. The real primary subject.
2. The real secondary subject/object.
3. How to reframe the composition.
4. How to enlarge the primary subject.
5. What contextual elements must remain.
6. How to simplify the background.
7. How to create subject separation.
8. Lighting treatment.
9. Color treatment.
10. Visual hierarchy.
11. Thumbnail headline.
12. Secondary text if appropriate.
13. Typography style.
14. Text placement.
15. Mobile optimization.
16. 16:9 output.
17. Photorealism.
18. What Gemini must NOT invent.

Do NOT output generic advice.

Write concrete visual instructions for THIS SPECIFIC IMAGE.

============================================================
OUTPUT FORMAT
============================================================

Return ONLY:

GEMINI_PROMPT:

followed by ONE complete Gemini-ready prompt.

Do NOT output:

- analysis
- reasoning
- scores
- alternatives
- multiple prompts
- explanations
- internal thinking

Only return the final Gemini prompt.
"""


# ============================================================
# MAIN
# ============================================================

def main():

    print()
    print("=" * 70)
    print("QWEN V4 → GEMINI THUMBNAIL REDESIGN PROMPT")
    print("=" * 70)
    print()

    thumbnail_path = find_thumbnail()

    if thumbnail_path is None:
        print("ERROR: No thumbnail found.")
        print(f"Checked directory: {THUMBNAIL_DIR}")
        return

    print(f"Image found: {thumbnail_path}")

    image_size = thumbnail_path.stat().st_size

    print(f"Image size: {image_size:,} bytes")
    print(f"Sending thumbnail + title to {MODEL}...")
    print()

    # --------------------------------------------------------
    # Load image
    # --------------------------------------------------------

    with open(thumbnail_path, "rb") as f:
        image_bytes = f.read()

    image_base64 = base64.b64encode(image_bytes).decode("utf-8")

    # --------------------------------------------------------
    # User instruction
    # --------------------------------------------------------

    user_prompt = f"""
Analyze the attached ORIGINAL YouTube thumbnail carefully.

Verified video title:

"{VIDEO_TITLE}"

Create ONE production-ready Gemini image-editing prompt.

The goal is NOT to simply enhance the photograph.

The goal is to transform the source into a professionally art-directed,
high-CTR YouTube thumbnail.

Use the real subjects and objects from the image as the source material,
but redesign the composition aggressively and intelligently.

The final Gemini result should have:

- a much stronger focal subject
- stronger subject/background separation
- professional thumbnail composition
- deliberate use of contextual objects
- stronger lighting and color hierarchy
- simplified background
- bold YouTube-style typography
- a short headline such as "BIKE LICENSE TRIAL"
- "NEPAL" as supporting text when appropriate
- strong mobile readability
- 16:9 composition
- photorealistic appearance

Do not allow the prompt to become a generic photo-enhancement prompt.

Do not tell Gemini to preserve the original composition.

Preserve the actual story and real source subjects, but redesign their
presentation for YouTube.

Do not generate an image.

Return ONLY:

GEMINI_PROMPT:

followed by the final Gemini-ready prompt.
"""

    # --------------------------------------------------------
    # Qwen call
    # --------------------------------------------------------

    try:

        response = ollama.chat(
            model=MODEL,
            messages=[
                {
                    "role": "system",
                    "content": SYSTEM_PROMPT,
                },
                {
                    "role": "user",
                    "content": user_prompt,
                    "images": [image_base64],
                },
            ],
        )

    except Exception as e:

        print("=" * 70)
        print("QWEN ERROR")
        print("=" * 70)
        print()
        print(str(e))
        print()
        return

    # --------------------------------------------------------
    # Extract response content
    # --------------------------------------------------------

    content = ""

    try:
        content = response["message"]["content"]
    except Exception:
        pass

    if not content:

        try:
            content = response.message.content
        except Exception:
            pass

    # --------------------------------------------------------
    # Empty response
    # --------------------------------------------------------

    if not content or not content.strip():

        print("=" * 70)
        print("[NO FINAL CONTENT RETURNED]")
        print("=" * 70)
        print()

        print("Raw response:")
        print(response)

        return

    content = content.strip()

    # --------------------------------------------------------
    # Remove accidental markdown fences
    # --------------------------------------------------------

    if content.startswith("```"):

        lines = content.splitlines()

        if lines:
            lines = lines[1:]

        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]

        content = "\n".join(lines).strip()

    # --------------------------------------------------------
    # Output
    # --------------------------------------------------------

    print("=" * 70)
    print("QWEN V4 → GEMINI THUMBNAIL REDESIGN PROMPT")
    print("=" * 70)
    print()
    print(content)
    print()
    print("=" * 70)
    print("END")
    print("=" * 70)
    print()


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    main()
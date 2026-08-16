"""
run_phase16_production_run.py
=============================
Phase 16.0 — Full End-to-End Production Diagnostic Run.

Executes the complete integrated production path across:
1. Ey_SfwEZPR0 (Bike License Trial)
2. 0EyJaqz8xyw (Truck & Vehicle Maintenance / Mechanic)

Saves all intermediate and final production artifacts into output/phase16_production_run/.
"""

import datetime
import json
from pathlib import Path
import shutil
import time

from PIL import Image

from modules.csv_reader import Creator
from modules.models import (
    AssetManifest,
    GeminiPromptPackage,
    NativeCompositorParams,
    ThumbnailData,
    VideoMetadata,
)
from modules.native_thumbnail_compositor import compose_native_thumbnail
from modules.pre_gemini_composition import generate_pre_gemini_composition
from modules.qwen_thumbnail_prompt import process_qwen_prompt
from modules.source_asset_extractor import extract_source_assets
from modules.thumbnail_creative_judge import evaluate_thumbnail_creative_quality
from modules.thumbnail_downloader import process_thumbnail
from modules.thumbnail_qa_checker import run_thumbnail_qa
from modules.youtube_metadata import process_video


def run_production_pipeline_for_video(video_id: str, video_url: str, creator_email: str, out_base_dir: Path) -> dict:
    t0 = time.perf_counter()
    print("\n" + "=" * 80)
    print(f"EXECUTING FULL END-TO-END PRODUCTION PIPELINE: {video_id}")
    print("=" * 80)

    vid_prod_dir = out_base_dir / video_id
    vid_prod_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir = Path(r"C:\Users\iafsa\.gemini\antigravity-cli\brain\f8b7e056-57cd-4602-9e7b-4e9ab637f9d3")

    report = {
        "video_id": video_id,
        "video_url": video_url,
        "creator_email": creator_email,
        "stages": {},
        "artifacts": {},
        "scores": {},
        "decision": None,
    }

    # -------------------------------------------------------------------------
    # Stage 1: Video Metadata & Transcript (M2)
    # -------------------------------------------------------------------------
    print(f"[Stage 1] Loading/Fetching Video Metadata & Transcript...")
    creator = Creator(email=creator_email, video_url=video_url)
    try:
        metadata: VideoMetadata = process_video(creator, enable_oembed_fallback=True)
        report["stages"]["metadata"] = "SUCCESS"
        report["title"] = metadata.title
        report["channel"] = metadata.uploader
        report["has_transcript"] = bool(metadata.transcript)
        print(f"  Title: {metadata.title}")
        print(f"  Channel: {metadata.uploader}")
    except Exception as exc:
        print(f"  Error in Stage 1: {exc}")
        report["stages"]["metadata"] = f"ERROR: {exc}"
        return report

    # -------------------------------------------------------------------------
    # Stage 2: Thumbnail Download / Verification (M3)
    # -------------------------------------------------------------------------
    print(f"\n[Stage 2] Downloading/Verifying Source Thumbnail...")
    try:
        thumb_data: ThumbnailData = process_thumbnail(metadata)
        src_thumb_path = Path(thumb_data.thumbnail_path)
        report["stages"]["thumbnail_download"] = "SUCCESS"
        report["artifacts"]["source_thumbnail"] = str(src_thumb_path)
        print(f"  Source Thumbnail: {src_thumb_path} (exists={src_thumb_path.exists()})")
        # Save artifact
        shutil.copy2(src_thumb_path, vid_prod_dir / "01_original_thumbnail.jpg")
    except Exception as exc:
        print(f"  Error in Stage 2: {exc}")
        report["stages"]["thumbnail_download"] = f"ERROR: {exc}"
        return report

    # -------------------------------------------------------------------------
    # Stage 3: Qwen Vision Redesign Blueprint
    # -------------------------------------------------------------------------
    print(f"\n[Stage 3] Running Qwen Vision Multi-Modal Analysis & Blueprint...")
    try:
        pkg_dir = Path("D:/Afsar/app development/AI Thumbnail Studio/data/prompt_packages")
        prompt_pkg: GeminiPromptPackage = process_qwen_prompt(
            thumb_data,
            force_refresh=False,
            package_dir=pkg_dir,
        )
        report["stages"]["qwen_vision"] = "SUCCESS"
        blueprint = prompt_pkg.blueprint
        report["blueprint_summary"] = {
            "thumbnail_type": blueprint.source.thumbnail_type if blueprint else None,
            "primary_subject": blueprint.source.primary_subject if blueprint else None,
            "recommended_crop": blueprint.composition.recommended_crop if blueprint and blueprint.composition else None,
            "headline": blueprint.typography.headline if blueprint and blueprint.typography else None,
        }
        print(f"  Primary Subject: {blueprint.source.primary_subject if blueprint else 'N/A'}")
        print(f"  Recommended Crop: {blueprint.composition.recommended_crop if blueprint and blueprint.composition else 'N/A'}")
        # Save artifact
        (vid_prod_dir / "02_qwen_blueprint.json").write_text(
            blueprint.model_dump_json(indent=2) if blueprint else "{}", encoding="utf-8"
        )
    except Exception as exc:
        print(f"  Error in Stage 3: {exc}")
        report["stages"]["qwen_vision"] = f"ERROR: {exc}"
        blueprint = None

    # -------------------------------------------------------------------------
    # Stage 4: Source Asset Extraction & Hero Resolution
    # -------------------------------------------------------------------------
    print(f"\n[Stage 4] Extracting Source Assets & Resolving Hero Subject...")
    try:
        manifest_dir = Path("D:/Afsar/app development/AI Thumbnail Studio/data/extracted_assets")
        manifest: AssetManifest = extract_source_assets(
            thumbnail_path=src_thumb_path,
            blueprint=blueprint,
            video_id=video_id,
            force_refresh=False,
            assets_dir=manifest_dir,
        )
        report["stages"]["asset_extraction"] = "SUCCESS"
        report["assets_count"] = len(manifest.assets)
        print(f"  Extracted Assets: {len(manifest.assets)}")
        for a in manifest.assets:
            print(f"   - {a.asset_id} ({a.type}, tier={a.tier}, alpha={a.has_alpha}, is_hero={a.is_hero})")

        (vid_prod_dir / "03_asset_manifest.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
        # Copy hero cutout if present
        hero_assets = [a for a in manifest.assets if a.is_hero and a.has_alpha and a.path and Path(a.path).exists()]
        if hero_assets:
            shutil.copy2(hero_assets[0].path, vid_prod_dir / "04_hero_cutout.png")
            print(f"  Hero Cutout Saved: {hero_assets[0].asset_id}")
    except Exception as exc:
        print(f"  Error in Stage 4: {exc}")
        report["stages"]["asset_extraction"] = f"ERROR: {exc}"
        manifest = None

    # -------------------------------------------------------------------------
    # Stage 5: Pre-Gemini Composition Engine (1280x720 16:9 Base)
    # -------------------------------------------------------------------------
    print(f"\n[Stage 5] Generating Pre-Gemini Composition Base (1280x720)...")
    try:
        comp_dir = Path(f"D:/Afsar/app development/AI Thumbnail Studio/data/compositions/{video_id}")
        comp_img_path, comp_meta = generate_pre_gemini_composition(
            video_id=video_id,
            source_image_path=src_thumb_path,
            blueprint=blueprint,
            manifest=manifest,
            output_dir=comp_dir,
        )
        report["stages"]["pre_gemini_composition"] = "SUCCESS"
        report["pre_gemini_crop"] = comp_meta.crop_rectangle
        report["pre_gemini_status"] = comp_meta.composition_status
        report["pre_gemini_hero_ratio"] = comp_meta.hero_area_ratio
        print(f"  Pre-Gemini Crop: {comp_meta.crop_rectangle} -> 1280x720")
        print(f"  Status: {comp_meta.composition_status} (HeroRatio={comp_meta.hero_area_ratio:.2f})")
        shutil.copy2(comp_img_path, vid_prod_dir / "05_pre_gemini_composition.png")
    except Exception as exc:
        print(f"  Error in Stage 5: {exc}")
        report["stages"]["pre_gemini_composition"] = f"ERROR: {exc}"
        comp_img_path = src_thumb_path
        comp_meta = None

    # -------------------------------------------------------------------------
    # Stage 6: Native Thumbnail Compositor
    # -------------------------------------------------------------------------
    print(f"\n[Stage 6] Executing Native Thumbnail Compositor...")
    try:
        # Determine headline text
        headline = None
        if blueprint and blueprint.typography and blueprint.typography.headline:
            headline = blueprint.typography.headline
        elif metadata and metadata.title:
            headline = metadata.title.split("|")[0].split("-")[0].strip()[:24]

        # Use scale 1.15 if hero resolved, else 1.0
        scale = 1.15 if (comp_meta and comp_meta.hero_bbox) else 1.0
        offset = (60, 0) if (comp_meta and comp_meta.hero_bbox) else (0, 0)

        params = NativeCompositorParams(
            background_mode="BACKGROUND_BLUR",
            background_blur_radius=18.0,
            background_dim_factor=0.78,
            hero_scale_factor=scale,
            hero_position_offset=offset,
            headline_text=headline or "ACTION PREVIEW",
            headline_font_name="impact",
            headline_font_size=76,
            headline_color="#FFFFFF",
            stroke_color="#000000",
            stroke_width=5,
            shadow_offset=(5, 5),
            shadow_color="#000000",
            text_placement_anchor="top_right",
            add_text_backing_box=False,
            contrast_factor=1.18,
            brightness_factor=1.03,
            saturation_factor=1.22,
            sharpness_factor=1.30,
            add_vignette=True,
            vignette_strength=0.28,
        )

        native_thumb_path, native_meta = compose_native_thumbnail(
            video_id=video_id,
            source_image_path=src_thumb_path,
            blueprint=blueprint,
            manifest=manifest,
            params=params,
            output_dir=comp_dir,
        )
        report["stages"]["native_compositor"] = "SUCCESS"
        report["native_canvas"] = native_meta.canvas_dimensions
        report["cutout_used"] = native_meta.cutout_used
        print(f"  Native Thumbnail Composited: {native_thumb_path}")
        print(f"  Canvas: {native_meta.canvas_dimensions}, Cutout Used: {native_meta.cutout_used}")

        shutil.copy2(native_thumb_path, vid_prod_dir / "06_native_thumbnail.png")
        clean_bg_plate = comp_dir / "clean_background_plate.png"
        if clean_bg_plate.exists():
            shutil.copy2(clean_bg_plate, vid_prod_dir / "05b_clean_background_plate.png")

    except Exception as exc:
        print(f"  Error in Stage 6: {exc}")
        report["stages"]["native_compositor"] = f"ERROR: {exc}"
        native_thumb_path = comp_img_path

    # -------------------------------------------------------------------------
    # Stage 7: Technical QA Checker
    # -------------------------------------------------------------------------
    print(f"\n[Stage 7] Running Technical QA Checker...")
    qa_dir = vid_prod_dir / "qa"
    qa_dir.mkdir(parents=True, exist_ok=True)
    try:
        pkg_path = pkg_dir / f"{video_id}.json"
        tech_qa = run_thumbnail_qa(
            video_id=video_id,
            source_thumbnail_path=src_thumb_path,
            generated_thumbnail_path=native_thumb_path,
            prompt_package_path=pkg_path if pkg_path.exists() else None,
            qa_dir=qa_dir,
        )
        report["stages"]["technical_qa"] = "SUCCESS"
        report["scores"]["technical_qa_score"] = tech_qa.scores.overall_score
        report["scores"]["technical_qa_status"] = tech_qa.overall_status
        print(f"  Technical QA Score: {tech_qa.scores.overall_score:.1f}/100 (Status: {tech_qa.overall_status})")
    except Exception as exc:
        print(f"  Error in Stage 7: {exc}")
        report["stages"]["technical_qa"] = f"ERROR: {exc}"
        tech_qa = None

    # -------------------------------------------------------------------------
    # Stage 8: Creative QA Judge (Qwen3-VL)
    # -------------------------------------------------------------------------
    print(f"\n[Stage 8] Running Creative QA Judge (Qwen3-VL)...")
    try:
        creative_qa = evaluate_thumbnail_creative_quality(
            video_id=video_id,
            candidate_image_path=native_thumb_path,
            source_thumbnail_path=src_thumb_path,
            blueprint=blueprint,
            asset_manifest=manifest,
            video_title=metadata.title if metadata else "",
            attempt_number=1,
            qa_dir=qa_dir,
        )
        score = creative_qa.scores.overall_creative_score if creative_qa else 0.0
        report["stages"]["creative_qa"] = "SUCCESS"
        report["scores"]["creative_qa_score"] = score
        report["scores"]["creative_decision"] = creative_qa.decision if creative_qa else "ERROR"
        report["scores"]["thumbnail_design_type"] = creative_qa.thumbnail_design_type if creative_qa else "UNKNOWN"
        report["scores"]["creative_breakdown"] = {
            k: v.score for k, v in creative_qa.scores.__dict__.items() if hasattr(v, "score")
        } if creative_qa else {}
        print(f"  Creative QA Score: {score:.2f}/100 (Decision: {creative_qa.decision})")
    except Exception as exc:
        print(f"  Error in Stage 8: {exc}")
        report["stages"]["creative_qa"] = f"ERROR: {exc}"
        creative_qa = None

    # -------------------------------------------------------------------------
    # Stage 9: Final Candidate Selection & Artifacts Export
    # -------------------------------------------------------------------------
    final_output_path = vid_prod_dir / "07_final_selected_thumbnail.png"
    shutil.copy2(native_thumb_path, final_output_path)
    report["artifacts"]["final_thumbnail"] = str(final_output_path)

    # Copy to main artifacts dir for inspection
    shutil.copy2(src_thumb_path, artifacts_dir / f"{video_id}_original.jpg")
    shutil.copy2(comp_img_path, artifacts_dir / f"{video_id}_pre_gemini.png")
    shutil.copy2(native_thumb_path, artifacts_dir / f"{video_id}_native_compositor.png")
    shutil.copy2(final_output_path, artifacts_dir / f"{video_id}_final_selected.png")

    report["duration_seconds"] = round(time.perf_counter() - t0, 2)
    report_json_path = vid_prod_dir / "production_run_summary.json"
    report_json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main():
    print("=" * 80)
    print("PHASE 16.0 — FULL END-TO-END PRODUCTION RUN")
    print("=" * 80)

    out_base = Path("D:/Afsar/app development/AI Thumbnail Studio/output/phase16_production_run")
    out_base.mkdir(parents=True, exist_ok=True)

    videos = [
        {
            "video_id": "Ey_SfwEZPR0",
            "video_url": "https://www.youtube.com/watch?v=Ey_SfwEZPR0",
            "creator_email": "Test@gmail.com",
        },
        {
            "video_id": "0EyJaqz8xyw",
            "video_url": "https://www.youtube.com/watch?v=0EyJaqz8xyw",
            "creator_email": "tre@gmail.com",
        },
    ]

    all_reports = []
    for v in videos:
        rep = run_production_pipeline_for_video(
            video_id=v["video_id"],
            video_url=v["video_url"],
            creator_email=v["creator_email"],
            out_base_dir=out_base,
        )
        all_reports.append(rep)

    summary_file = out_base / "phase16_all_videos_summary.json"
    summary_file.write_text(json.dumps(all_reports, indent=2), encoding="utf-8")
    print("\n" + "=" * 80)
    print("PHASE 16.0 PRODUCTION RUN COMPLETE")
    print("=" * 80)
    for r in all_reports:
        print(f"Video {r['video_id']}: Tech QA = {r['scores'].get('technical_qa_score', 'N/A')} | Creative QA = {r['scores'].get('creative_qa_score', 'N/A')} | Duration = {r.get('duration_seconds', 0)}s")


if __name__ == "__main__":
    main()

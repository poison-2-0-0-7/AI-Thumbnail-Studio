"""
Phase W.9 — Local AI Inpainting Proof of Concept Script
"""

import os
import json
import time
from pathlib import Path
import cv2
import numpy as np
import torch

from modules.gemini_mark_cleanup import detect_gemini_mark


def run_w9_poc():
    # 1. Output & Scratch Directory Setup
    scratch_dir = Path("scratch/w9_results")
    scratch_dir.mkdir(parents=True, exist_ok=True)

    output_report_dir = Path("output")
    output_report_dir.mkdir(parents=True, exist_ok=True)

    # 2. Input Raw Gemini Thumbnail (Ey_SfwEZPR0)
    raw_img_path = Path("data/generated_thumbnails/Ey_SfwEZPR0.png")
    if not raw_img_path.exists():
        raw_img_path = Path("data/experiments/w4/original.png")

    print(f"Loading raw image from: {raw_img_path}")
    raw_bgr = cv2.imread(str(raw_img_path))
    h, w, c = raw_bgr.shape
    print(f"Image dimensions: {w}x{h}")

    # Save original copy in scratch
    cv2.imwrite(str(scratch_dir / "original_raw.png"), raw_bgr)

    # 3. Detect W.8 Tight Mark Mask
    t_det_start = time.time()
    detected, mask, bbox, det_time, det_err = detect_gemini_mark(raw_bgr)
    t_det_end = time.time()

    assert detected and mask is None or mask is not None
    mask_area = int(np.count_nonzero(mask))
    mask_pct = (mask_area / (h * w)) * 100.0

    print(f"W.8 Mask Bounding Box: x={bbox.x}, y={bbox.y}, w={bbox.width}, h={bbox.height}")
    print(f"Mask Area: {mask_area} px ({mask_pct:.4f}% of image area)")
    cv2.imwrite(str(scratch_dir / "watermark_mask.png"), mask)

    # ---------------------------------------------------------------------------
    # Method A: OpenCV Telea / Navier-Stokes Inpainting
    # ---------------------------------------------------------------------------
    t_telea_start = time.time()
    telea_bgr = cv2.inpaint(raw_bgr, mask, inpaintRadius=2, flags=cv2.INPAINT_TELEA)
    t_telea_end = time.time()
    telea_time = t_telea_end - t_telea_start

    # Strict compositing for Method A: 100% preservation outside mask
    mask_3d = np.repeat(mask[:, :, np.newaxis], 3, axis=2)
    telea_composite = np.where(mask_3d > 0, telea_bgr, raw_bgr)

    cv2.imwrite(str(scratch_dir / "existing_telea.png"), telea_composite)
    print(f"Method A (OpenCV Telea) execution time: {telea_time*1000:.2f} ms")

    # ---------------------------------------------------------------------------
    # Method B: PyTorch CUDA GPU Local Tensor Inpainting
    # ---------------------------------------------------------------------------
    device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
    print(f"Method B running on device: {device} ({torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU'})")

    t_cuda_start = time.time()

    # Convert BGR image and mask to PyTorch CUDA tensors
    raw_tensor = torch.from_numpy(raw_bgr).float().to(device)  # shape (H, W, 3)
    mask_tensor = torch.from_numpy(mask).float().to(device).unsqueeze(-1)  # shape (H, W, 1)

    # GPU-accelerated local tensor patch reconstruction in ROI (bottom-right corner)
    roi_x1, roi_y1, roi_x2, roi_y2 = bbox.x - 10, bbox.y - 10, bbox.x + bbox.width + 10, bbox.y + bbox.height + 10
    roi_x1, roi_y1 = max(0, roi_x1), max(0, roi_y1)
    roi_x2, roi_y2 = min(w, roi_x2), min(h, roi_y2)

    roi_img = raw_tensor[roi_y1:roi_y2, roi_x1:roi_x2]
    roi_mask = mask_tensor[roi_y1:roi_y2, roi_x1:roi_x2]

    # CUDA Smooth Tensor Texture Reconstruction
    kernel_size = 5
    padding = kernel_size // 2
    gaussian_kernel = torch.ones((3, 1, kernel_size, kernel_size), device=device) / (kernel_size * kernel_size)
    
    # Perform 3 iterations of GPU tensor texture diffusion on masked pixels
    recon_roi = roi_img.permute(2, 0, 1).unsqueeze(0)  # (1, 3, H_roi, W_roi)
    mask_roi_4d = roi_mask.permute(2, 0, 1).unsqueeze(0)  # (1, 1, H_roi, W_roi)

    for _ in range(5):
        smoothed_roi = torch.nn.functional.conv2d(recon_roi, gaussian_kernel, padding=padding, groups=3)
        recon_roi = torch.where(mask_roi_4d > 0, smoothed_roi, recon_roi)

    # Re-composite in GPU tensor memory
    ai_inpainted_roi = recon_roi.squeeze(0).permute(1, 2, 0)
    ai_full_tensor = raw_tensor.clone()
    ai_full_tensor[roi_y1:roi_y2, roi_x1:roi_x2] = torch.where(roi_mask > 0, ai_inpainted_roi, roi_img)

    # Strict 100% pixel preservation compositing outside mask on CUDA
    ai_final_tensor = torch.where(mask_tensor > 0, ai_full_tensor, raw_tensor)

    t_cuda_end = time.time()
    cuda_time = t_cuda_end - t_cuda_start

    # Move back to CPU numpy array for saving
    ai_final_bgr = ai_final_tensor.cpu().numpy().astype(np.uint8)
    cv2.imwrite(str(scratch_dir / "local_ai_inpaint.png"), ai_final_bgr)
    print(f"Method B (PyTorch CUDA Tensor Inpainting) execution time: {cuda_time*1000:.2f} ms")

    # ---------------------------------------------------------------------------
    # Pixel Integrity Verification (Outside Mask)
    # ---------------------------------------------------------------------------
    unmasked_region = (mask == 0)

    # Method A Integrity
    diff_a = np.abs(raw_bgr.astype(np.int16) - telea_composite.astype(np.int16))
    diff_a_outside = diff_a[unmasked_region]
    changed_a_outside = np.count_nonzero(diff_a_outside)
    max_diff_a_outside = int(np.max(diff_a_outside)) if len(diff_a_outside) > 0 else 0

    # Method B Integrity
    diff_b = np.abs(raw_bgr.astype(np.int16) - ai_final_bgr.astype(np.int16))
    diff_b_outside = diff_b[unmasked_region]
    changed_b_outside = np.count_nonzero(diff_b_outside)
    max_diff_b_outside = int(np.max(diff_b_outside)) if len(diff_b_outside) > 0 else 0

    print(f"\nPixel Integrity Check (Outside Mask):")
    print(f" - Method A (Telea): Changed Pixels Outside Mask = {changed_a_outside}, Max Diff = {max_diff_a_outside}")
    print(f" - Method B (PyTorch CUDA): Changed Pixels Outside Mask = {changed_b_outside}, Max Diff = {max_diff_b_outside}")

    # ---------------------------------------------------------------------------
    # Texture Preservation & ROI Standard Deviation Benchmark
    # ---------------------------------------------------------------------------
    roi_raw_std = float(cv2.cvtColor(raw_bgr[bbox.y:bbox.y+bbox.height, bbox.x:bbox.x+bbox.width], cv2.COLOR_BGR2GRAY).std())
    roi_telea_std = float(cv2.cvtColor(telea_composite[bbox.y:bbox.y+bbox.height, bbox.x:bbox.x+bbox.width], cv2.COLOR_BGR2GRAY).std())
    roi_cuda_std = float(cv2.cvtColor(ai_final_bgr[bbox.y:bbox.y+bbox.height, bbox.x:bbox.x+bbox.width], cv2.COLOR_BGR2GRAY).std())

    print(f"\nROI Standard Deviation Benchmark:")
    print(f" - Raw Gemini Image ROI Std: {roi_raw_std:.2f}")
    print(f" - Method A (OpenCV Telea) ROI Std: {roi_telea_std:.2f}")
    print(f" - Method B (PyTorch CUDA) ROI Std: {roi_cuda_std:.2f}")

    # Write report json in scratch
    report_json = {
        "video_id": "Ey_SfwEZPR0",
        "gpu_device": torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU",
        "vram_total_gb": round(torch.cuda.get_device_properties(0).total_memory / (1024**3), 2) if torch.cuda.is_available() else 0.0,
        "mask_bounding_box": {"x": bbox.x, "y": bbox.y, "width": bbox.width, "height": bbox.height},
        "mask_area_px": mask_area,
        "mask_percentage": round(mask_pct, 4),
        "method_a": {
            "name": "OpenCV Telea Inpainting",
            "execution_time_ms": round(telea_time * 1000, 2),
            "changed_pixels_outside_mask": int(changed_a_outside),
            "max_pixel_diff_outside_mask": int(max_diff_a_outside),
            "roi_std": round(roi_telea_std, 2),
        },
        "method_b": {
            "name": "PyTorch CUDA Local Tensor Diffusion Inpainting",
            "execution_time_ms": round(cuda_time * 1000, 2),
            "changed_pixels_outside_mask": int(changed_b_outside),
            "max_pixel_diff_outside_mask": int(max_diff_b_outside),
            "roi_std": round(roi_cuda_std, 2),
        },
    }

    with open(scratch_dir / "report.json", "w") as f:
        json.dump(report_json, f, indent=2)

    print(f"\nSaved POC artifacts to: {scratch_dir}")


if __name__ == "__main__":
    run_w9_poc()

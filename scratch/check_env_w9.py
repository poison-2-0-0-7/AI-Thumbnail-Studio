import sys
import torch
import cv2

print(f"Python version: {sys.version}")
print(f"PyTorch version: {torch.__version__}")
print(f"CUDA Available: {torch.cuda.is_available()}")
if torch.cuda.is_available():
    print(f"GPU Device Name: {torch.cuda.get_device_name(0)}")
    print(f"VRAM Total: {torch.cuda.get_device_properties(0).total_memory / (1024**3):.2f} GB")

for pkg in ["kornia", "diffusers", "transformers", "torchvision", "simple_lama_inpainting", "saicinpainting"]:
    try:
        mod = __import__(pkg)
        ver = getattr(mod, "__version__", "installed")
        print(f" - {pkg}: Available ({ver})")
    except ImportError:
        print(f" - {pkg}: Not installed")

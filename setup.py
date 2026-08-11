from setuptools import setup, find_packages

setup(
    name="ai-thumbnail-studio",
    version="1.0.0",
    description="AI Thumbnail Studio — Automated YouTube Thumbnail Analysis & Redesign Pipeline",
    author="AI Thumbnail Studio Team",
    packages=find_packages(where="modules"),
    package_dir={"": "modules"},
)

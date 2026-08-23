from setuptools import setup, find_packages

setup(
    name="ai-thumbnail-studio",
    version="1.0.0",
    description="AI Thumbnail Studio — Automated YouTube Thumbnail Analysis & Redesign Pipeline",
    author="AI Thumbnail Studio Team",
    packages=find_packages(include=["modules", "modules.*"]),
    entry_points={
        "console_scripts": [
            "tai = modules.cli:main",
            "tai--1 = modules.cli:main",
            "tai--2 = modules.cli:main",
            "tai--3 = modules.cli:main",
            "tai--4 = modules.cli:main",
            "tai--5 = modules.cli:main",
            "tai--10 = modules.cli:main",
            "tai--20 = modules.cli:main",
            "tai--50 = modules.cli:main",
            "tai--100 = modules.cli:main",
        ],
    },
)



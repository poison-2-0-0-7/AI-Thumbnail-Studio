"""Register the windowed TAI executable for Win+R on Windows."""

import sys
import sysconfig
from pathlib import Path


def main() -> int:
    if sys.platform != "win32":
        print("Win+R registration is available on Windows.")
        return 1

    import winreg

    script_dirs = [
        Path(sysconfig.get_path("scripts")),
        Path(sysconfig.get_path("scripts", scheme=sysconfig.get_preferred_scheme("user"))),
    ]
    launcher = next(
        (folder / "tai-desktop.exe" for folder in script_dirs if (folder / "tai-desktop.exe").is_file()),
        None,
    )
    if launcher is None:
        print("Install this project with this Python interpreter before registering TAI.")
        return 1

    app_path = r"Software\Microsoft\Windows\CurrentVersion\App Paths\tai.exe"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, app_path) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(launcher))
    print(f"Win+R tai opens {launcher}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Windows taskbar identity and icon for the Gemini Workbench."""

from pathlib import Path

APP_ID = "AIThumbnailStudio.GeminiWorkbench"


def set_workbench_taskbar_icon(hwnd: int, icon_path: Path) -> None:
    """Set the shell icon for the native Workbench window."""
    import win32con
    import win32gui
    from win32com.propsys import propsys, pscon

    icon_path = icon_path.resolve()
    store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
    store.SetValue(pscon.PKEY_AppUserModel_RelaunchIconResource, propsys.PROPVARIANTType(f"{icon_path},0"))
    store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID))

    large_icons, small_icons = win32gui.ExtractIconEx(str(icon_path), 0, 1)
    for size, handles in ((win32con.ICON_BIG, large_icons), (win32con.ICON_SMALL, small_icons)):
        if handles:
            win32gui.SendMessage(hwnd, win32con.WM_SETICON, size, handles[0])

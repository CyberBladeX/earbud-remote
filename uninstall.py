"""
Removes Earbud Remote from Windows auto-start.

This intentionally does not delete config.json or Python packages.
The currently running background process will stop after sign-out/restart,
or it can be ended manually in Task Manager as pythonw.exe.
"""

import os
import winreg

APP_NAME = "EarbudRemote"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def main():
    if os.name != "nt":
        raise SystemExit("This uninstaller is for Windows.")

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            RUN_KEY,
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            winreg.DeleteValue(key, APP_NAME)
        print("Removed Earbud Remote from Windows auto-start.")
    except FileNotFoundError:
        print("Earbud Remote was not registered in Windows auto-start.")

    print()
    print("The current background process, config.json, and dependencies were not deleted.")
    print("To stop it now, end the Earbud Remote pythonw.exe process in Task Manager,")
    print("or simply sign out/restart Windows.")


if __name__ == "__main__":
    main()

r"""Makes Jarvis start automatically (in the background, with the pop-up HUD) when you log in.

Install:    .venv\Scripts\python install_startup.py
Remove:     .venv\Scripts\python install_startup.py --remove
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PYTHONW = os.path.join(HERE, ".venv", "Scripts", "pythonw.exe")
STARTUP = os.path.join(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs", "Startup")
DESKTOP = os.path.join(os.path.expanduser("~"), "Desktop")
SHORTCUTS = [os.path.join(STARTUP, "Jarvis.lnk"), os.path.join(DESKTOP, "Jarvis.lnk")]


def make_shortcut(path: str) -> None:
    """Create a Windows shortcut that runs Jarvis in HUD mode without a terminal window."""
    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK); "
        "$s.TargetPath = $env:TARGET; $s.Arguments = 'jarvis.py --hud'; "
        "$s.WorkingDirectory = $env:WORKDIR; $s.Description = 'J.A.R.V.I.S.'; $s.Save()"
    )
    env = dict(os.environ, LNK=path, TARGET=PYTHONW, WORKDIR=HERE)
    subprocess.run(["powershell", "-NoProfile", "-Command", script], env=env, check=True)


def main() -> None:
    if "--remove" in sys.argv:
        for path in SHORTCUTS:
            if os.path.exists(path):
                os.remove(path)
                print(f"Removed {path}")
        print("Jarvis will no longer start automatically.")
        return
    for path in SHORTCUTS:
        make_shortcut(path)
        print(f"Created {path}")
    print("\nDone. Jarvis will now start by itself when you log in to Windows.\n"
          "You can also double-click 'Jarvis' on your Desktop to start it now.")


if __name__ == "__main__":
    main()

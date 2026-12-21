# -*- coding: utf-8 -*-
"""FastShot ინსტალერი: აშენებს exe-ს, აყენებს ავტოგაშვებას."""
import ctypes
import os
import subprocess
import sys
import tempfile

if not ctypes.windll.shell32.IsUserAnAdmin():
    ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, f'"{os.path.abspath(__file__)}"', None, 1)
    sys.exit()

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(os.environ["LOCALAPPDATA"], "FastShot")
EXE = os.path.join(TARGET, "fastshot.exe")
USER = f'{os.environ["USERDOMAIN"]}\\{os.environ["USERNAME"]}'

print("1/5 დამოკიდებულებები...")
subprocess.check_call([sys.executable, "-m", "pip", "install", "-q",
                       "mss", "keyboard", "pystray", "pillow", "pywinauto", "psutil",
                       "pyinstaller"])

print("2/5 აიქონი...")
from PIL import Image, ImageDraw
ico = os.path.join(tempfile.gettempdir(), "fastshot.ico")
img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((40, 80, 216, 192), 24, fill=(242, 242, 242, 255))
d.ellipse((96, 104, 160, 168), fill=(17, 17, 17, 255))
d.rectangle((104, 56, 152, 88), fill=(242, 242, 242, 255))
img.save(ico, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (256, 256)])

print("3/5 exe-ის აწყობა...")
args = [sys.executable, "-m", "PyInstaller", "--onefile", "--noconsole",
        "--name", "fastshot", "--icon", ico, "--uac-admin",
        "--hidden-import", "pystray._win32",
        "--hidden-import", "keyboard",
        "--hidden-import", "pywinauto",
        "--hidden-import", "pywinauto.controls.uiawrapper",
        "--hidden-import", "psutil",
        "--distpath", os.path.join(HERE, "dist"),
        "--workpath", os.path.join(HERE, "build"),
        "--specpath", HERE, "--noconfirm",
        os.path.join(HERE, "fastshot.pyw")]
try:
    subprocess.check_call(args)
except subprocess.CalledProcessError:
    args.remove("--uac-admin")
    subprocess.check_call(args)

print("4/5 ინსტალაცია...")
os.makedirs(TARGET, exist_ok=True)
subprocess.check_call(["taskkill", "/im", "fastshot.exe", "/f"],
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
import shutil
shutil.copy2(os.path.join(HERE, "dist", "fastshot.exe"), EXE)

xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>FastShot</Description><URI>\\FastShot</URI></RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{USER}</UserId><Delay>PT20S</Delay>
    <Repetition><Interval>PT3M</Interval><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>
  </LogonTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>{USER}</UserId>
    <LogonType>InteractiveToken</LogonType><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand><Enabled>true</Enabled>
    <Hidden>false</Hidden><RunOnlyIfIdle>false</RunOnlyIfIdle><WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Priority>4</Priority>
    <RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Author"><Exec><Command>{EXE}</Command>
    <WorkingDirectory>{TARGET}</WorkingDirectory></Exec></Actions>
</Task>"""

xpath = os.path.join(tempfile.gettempdir(), "fastshot_task.xml")
with open(xpath, "w", encoding="utf-16") as f:
    f.write(xml)
subprocess.check_call(["schtasks", "/create", "/tn", "FastShot", "/xml", xpath, "/f"])

print("5/5 FastShot-ის გაშვება...")
# ძველი ვერსიის ChromeFastShot ავტოგაშვების ჩანაწერის მოცილება.
import winreg
try:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                        r"Software\\Microsoft\\Windows\\CurrentVersion\\Run", 0,
                        winreg.KEY_SET_VALUE) as k:
        winreg.DeleteValue(k, "ChromeFastShot")
except FileNotFoundError:
    pass

# Chrome არ იხსნება და მის პროფილს/პარამეტრებს არ ვეხებით.
subprocess.Popen([EXE])
print(f"\nდაყენებულია: {EXE}\nავტოგაშვება ჩართულია. ჰოთკიზი: მძიმე + წერტილი")
input("\nEnter...")
# This Python file uses the following encoding: utf-8
# Binary resources for OnmyojiAutoScript AutoCheckinBigGod task
import os

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))

# Frida server compressed archive
FRIDA_SERVER_XZ = os.path.join(PACKAGE_DIR, "frida-server-17.6.2-android-x86_64.xz")

# ADB executable path
ADB_PATH = os.path.join(PACKAGE_DIR, "platform_tools", "adb.exe")

# platform-tools directory
PLATFORM_TOOLS_DIR = os.path.join(PACKAGE_DIR, "platform_tools")

# PlatformIO pre-script: stamps the build with FW_BUILD (Unix time, or the FW_BUILD
# environment variable in CI) so the display installs only newer over-the-air builds.
import os
import time

Import("env")  # noqa: F821 (provided by PlatformIO)

env.Append(CPPDEFINES=[("FW_BUILD", os.environ.get("FW_BUILD") or str(int(time.time())))])  # noqa: F821

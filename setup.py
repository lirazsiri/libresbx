"""Build configuration for LibreSBX's platform-specific data wheel."""

import platform
import runpy
import sys

from setuptools import setup
from setuptools.command.build_py import build_py
from setuptools.command.editable_wheel import editable_wheel
from setuptools.command.sdist import sdist

try:
    from setuptools.command.bdist_wheel import bdist_wheel
except ModuleNotFoundError:
    from wheel.bdist_wheel import bdist_wheel


def prepare_helpers():
    # The Windows host only supports attached terminals.
    if sys.platform == "win32":
        return
    # A release sdist already carries both helpers. Git checkouts do not.
    runpy.run_path("distribution/build-guest-tools.py")["build"](reuse=True)


class BuildPython(build_py):
    def run(self):
        prepare_helpers()
        super().run()


class SourceDist(sdist):
    def run(self):
        prepare_helpers()
        super().run()


class EditableWheel(editable_wheel):
    def run(self):
        prepare_helpers()
        super().run()


class PlatformWheel(bdist_wheel):
    """Mark the wheel non-pure without adding a Python ABI dependency."""

    def finalize_options(self):
        super().finalize_options()
        self.root_is_pure = False

    def get_tag(self):
        if sys.platform == "win32":
            if platform.machine().lower() not in {"x86_64", "amd64"} or sys.maxsize <= 2**32:
                raise RuntimeError("The Windows port requires x64 Python.")
            return "py3", "none", "win_amd64"
        if sys.platform == "darwin":
            return "py3", "none", (
                "macosx_14_0_arm64" if platform.machine() == "arm64"
                else "macosx_10_15_x86_64"
            )
        # The ELF payloads are static guest data. No extension or host ELF
        # dependency raises the runtime's glibc 2.28 minimum.
        if platform.machine() in {"arm64", "aarch64"}:
            return "py3", "none", "manylinux_2_28_aarch64"
        return "py3", "none", "manylinux_2_28_x86_64"


setup(cmdclass={
    "bdist_wheel": PlatformWheel,
    "build_py": BuildPython,
    "editable_wheel": EditableWheel,
    "sdist": SourceDist,
})

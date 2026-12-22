"""Build configuration for LibreSBX's platform-specific data wheel."""

from setuptools import setup
import sys
import platform

try:
    from setuptools.command.bdist_wheel import bdist_wheel
except ModuleNotFoundError:
    from wheel.bdist_wheel import bdist_wheel


class PlatformWheel(bdist_wheel):
    """Mark the wheel non-pure without adding a Python ABI dependency."""

    def finalize_options(self):
        super().finalize_options()
        self.root_is_pure = False

    def get_tag(self):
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


setup(cmdclass={"bdist_wheel": PlatformWheel})

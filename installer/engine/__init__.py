"""Native Inno Setup engine and UI-independent installation controller."""

from .controller import InstallResult, QaOptions, default_install_dir, launch_installed_app, run_install
from .protocol import InstallEvent
from .markers import read_install_marker

__all__ = ['InstallEvent', 'InstallResult', 'QaOptions', 'default_install_dir', 'launch_installed_app', 'read_install_marker', 'run_install']
